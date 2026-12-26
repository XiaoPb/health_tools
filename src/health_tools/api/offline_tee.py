"""SpO2 TEE 参数模板及隔离运行。"""

import json
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from health_tools.api.errors import RequestValidationError
from health_tools.api.models import ItemResult, ItemStatus, OfflineRequest, OfflineResult
from health_tools.api.operations import _batch
from health_tools.core.offline_input_filter import file_hash

_UI = {"bit_ctr": 69, "accx": 3, "accy": 4, "accz": 5, "ctr_en_flg": 0}


def discover(root: Path, pattern: str):
    if not root.is_dir():
        raise RequestValidationError(f"工具目录不存在: {root}")
    return sorted(path for path in root.rglob(pattern) if path.is_file())


def candidates(root: Path):
    return [
        path
        for path in discover(root, "goodix_spo2_config*_v*.c")
        if re.search(r"_v\d+\.c$", path.name, re.I)
    ]


def _pick(root, pattern, explicit, config):
    matches = [explicit.resolve()] if explicit else discover(root.resolve(), pattern)
    if not explicit and len(matches) > 1:
        # 先找配置所在目录，再逐级向上找同一工具包中的文件。
        for parent in config.resolve().parents:
            nearby = [p for p in matches if p.is_relative_to(parent)]
            if nearby:
                matches = nearby
                break
        version = config.stem.rsplit("_", 1)[-1].casefold()
        same_version = [p for p in matches if p.stem.casefold().endswith("_" + version)]
        if same_version:
            matches = same_version
    if len(matches) != 1 or not matches[0].is_file():
        raise RequestValidationError(f"请唯一指定 {pattern}: {matches}")
    return matches[0]


def _read(path):
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gbk")


def _scalar(value):
    value = re.split(r"//|/\*", value)[0].strip().rstrip(",").strip()
    if re.fullmatch(r"[01]+[bB]", value):
        return str(int(value[:-1], 2))
    if re.fullmatch(r"0[xX][0-9a-fA-F]+", value):
        return str(int(value, 16))
    if re.fullmatch(r"[+-]?\d+", value):
        return str(int(value))
    if re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?", value):
        return value
    raise RequestValidationError(f"无法解析 TEE 数值: {value}")


def _without_comments(path):
    return re.sub(r"/\*.*?\*/|//[^\n]*", " ", _read(path), flags=re.S)


def _fields(debug, config):
    groups = []
    body = _without_comments(config)
    if re.search(r"\bexternal_cfg\b", body):
        blocks = re.findall(r"\bexternal_cfg\s*=\s*\{([^{}]*)\}", body)
        if len(blocks) != 1:
            raise RequestValidationError(f"无法确定唯一 external_cfg: {config}")
        body = blocks[0]
    for path, lines, prefix in (
        (debug, _without_comments(debug).splitlines(), ""),
        (config, body.rstrip().removesuffix(",").split(","), r"\."),
    ):
        fields = {}
        for line in lines:
            line = line.strip()
            if path == debug and (line.startswith("#") or "=" not in line):
                continue
            match = re.fullmatch(prefix + r"([A-Za-z_]\w*)\s*=\s*(.+)", line)
            if not match or match[1] in fields:
                raise RequestValidationError(f"TEE 字段格式错误或重复: {path.name} {line[:80]}")
            fields[match[1]] = _scalar(match[2])
        if not fields:
            raise RequestValidationError(f"未找到 TEE 参数: {path}")
        groups.append(fields)
    return groups


def _check_log(log, argc, algo_count):
    with log.open("rb") as stream:
        for line in stream:
            for pattern, expected in (
                (rb"need para num\s*[:=]\s*(\d+)", argc),
                (rb"imported algo config.*?num\s*=\s*(\d+)", algo_count),
            ):
                match = re.search(pattern, line, re.I)
                if match and int(match[1]) != expected:
                    return f"TEE 参数数量不符，文件计算为 {expected}，工具报告为 {int(match[1])}"
    return ""


def _plan(request: OfflineRequest, config: Path, output: Path):
    root = request.tool_root
    exe = _pick(root, "TEE_Algorithm.exe", request.tee_exe, config)
    net = _pick(root, "goodix_spo2_net*.c", request.tee_net, config)
    debug = _pick(root, "debug_para*.txt", request.tee_debug, config)
    debug_items, algo_items = _fields(debug, config)
    fields = list(debug_items.items()) + list(algo_items.items())
    initial_rates = [float(v) for name, v in fields if name == "raw_fs"]
    overrides = (
        {}
        if request.tee_raw
        else {
            key: str(value) for key, value in _UI.items() if key in debug_items or key in algo_items
        }
    )
    for entry in request.tee_overrides:
        key, sep, value = entry.partition("=")
        if not sep:
            raise RequestValidationError(f"覆盖格式错误: {entry}")
        overrides[key.strip()] = _scalar(value)
    for key, value in overrides.items():
        indices = [
            i
            for i, (name, _) in enumerate(fields)
            if key == name or (key.isdigit() and int(key) == i + 4)
        ]
        if not indices:
            raise RequestValidationError(f"未知或不可修改的参数: {key}")
        for i in indices:
            fields[i] = (fields[i][0], str(value))
    if request.input_path is None:
        raise RequestValidationError("缺少输入目录")
    argv = [str(exe), str(request.input_path.resolve()), str(output.resolve()), str(net)]
    return argv + [value for _, value in fields], {
        "raw_fs_config": initial_rates,
        "raw_fs_argv": [i + 4 for i, (name, _) in enumerate(fields) if name == "raw_fs"],
        "debug": str(debug),
        "debug_sha256": file_hash(debug),
        "debug_fields": list(debug_items),
        "algo_fields": list(algo_items),
        "argc": len(argv) + len(fields),
    }


def build_arguments(request: OfflineRequest, config: Path, output: Path):
    return _plan(request, config, output)[0]


def _sta_sections(path):
    sections = {}
    section = "未分组"
    for line in _read(path).splitlines():
        marker = re.fullmatch(r"[*#=]+\s*(.+?)\s*[*#=]+\s*:?", line.strip())
        if marker:
            section = marker[1].strip().rstrip(":")
        elif line.strip():
            sections.setdefault(section, []).append(line)
    return sections


def _rate_groups(source, originals):
    """只读采样证据。未识别时间列的旧数据按默认值单列。"""
    import csv

    import pandas as pd

    from health_tools.core.check_sampling import rate_evidence
    from health_tools.core.checker import DataChecker

    groups = {}
    for name in originals:
        path = source / name
        if path.suffix.lower() != ".csv":
            continue
        rate = None
        try:
            with path.open(encoding="utf-8-sig", newline="") as handle:
                reader = csv.reader(handle)
                for skip in range(2):
                    header = next(reader, [])
                    if "TimeStamp" in header:
                        break
                else:
                    groups.setdefault(None, []).append(name)
                    continue
            frame = pd.read_csv(
                path, skiprows=skip, usecols=lambda col: col in ("FRAME_ID", "TimeStamp")
            )
            intervals, error = DataChecker._parse_timestamp_intervals_ms(frame["TimeStamp"])
            evidence = rate_evidence(frame, intervals, "FRAME_ID")
            rate = (
                "冲突"
                if error or evidence["rate_source"] == "时间戳冲突"
                else evidence["detected_hz"]
            )
        except (OSError, ValueError, KeyError, csv.Error):
            rate = "冲突"
        groups.setdefault(rate, []).append(name)
    return groups or {None: []}


def run_tee(request, ctx):
    root = request.tool_root.resolve()
    options = candidates(root)
    if request.do_list:
        return OfflineResult(_batch("offline", [], []), versions=tuple(p.stem for p in options))
    if request.preflight or request.quarantine or request.no_run:
        raise RequestValidationError("TEE 模式请使用 dry_run 预览参数")
    if not request.input_path or not request.input_path.is_dir() or not request.output_path:
        raise RequestValidationError("TEE 需要输入和输出目录")
    if request.timeout <= 0:
        raise RequestValidationError("超时必须大于零")
    output = request.output_path.resolve()
    if output.is_relative_to(request.input_path.resolve()):
        raise RequestValidationError("输出目录必须位于输入目录之外")
    wanted = [
        value.strip()
        for value in (request.versions or request.ver or "").split(",")
        if value.strip()
    ]
    if sum(bool(value) for value in (request.all_versions, request.ver, request.versions)) > 1:
        raise RequestValidationError("版本选择冲突")
    if request.all_versions:
        selected = options
    elif wanted:
        selected = []
        for name in wanted:
            matches = [p for p in options if name in (p.name, p.stem, p.stem.rsplit("_", 1)[-1])]
            if len(matches) != 1:
                raise RequestValidationError(f"版本不存在或不唯一: {name}")
            selected.extend(matches)
    else:
        selected = options if len(options) == 1 else []
    if not selected or len({p.stem.casefold() for p in selected}) != len(selected):
        raise RequestValidationError("请指定唯一版本或选择全部版本")
    plans = [(p, output / p.stem, *_plan(request, p, output / p.stem)) for p in selected]
    if any(folder.exists() for _, folder, _, _ in plans):
        raise RequestValidationError("版本输出目录已存在，请指定新目录")
    items, artifacts, logs = [], [], []
    source = request.input_path.resolve()
    originals = {str(p.relative_to(source)): file_hash(p) for p in source.rglob("*") if p.is_file()}
    groups = _rate_groups(source, originals)
    batches = []
    for config, folder, argv, metadata in plans:
        for hz, names in groups.items():
            destination = folder
            if len(groups) > 1:
                label = "unknown" if hz is None else "conflict" if hz == "冲突" else f"{hz:g}Hz"
                destination = folder / label
            chosen = {
                k: v for k, v in originals.items() if Path(k).suffix.lower() != ".csv" or k in names
            }
            batches.append(
                (
                    config,
                    destination,
                    [*argv[:2], str(destination.resolve()), *argv[3:]],
                    metadata,
                    hz,
                    chosen,
                )
            )
    for config, folder, argv, metadata, hz, selected_files in batches:
        ctx.check_cancelled("run")
        folder.mkdir(parents=True, exist_ok=False)
        manifest = folder / "tee.json"
        info = {
            **metadata,
            "argv": argv,
            "config": str(config),
            "config_sha256": file_hash(config),
            "exe_sha256": file_hash(Path(argv[0])),
            "net_sha256": file_hash(Path(argv[3])),
            "inputs": selected_files,
            "expected_hz": 25,
            "detected_hz": None if hz == "冲突" else hz,
            "run_hz": None,
            "rate_source": "项目默认" if hz is None else "时间戳",
            "rate_note": "偏离理论频率" if isinstance(hz, float) and hz != 25 else "",
            "dry_run": request.dry_run,
            "expected": ["*_result.csv", "sta_performance*.csv"],
        }
        reason = ""
        indices = metadata["raw_fs_argv"]
        planned = {float(argv[i]) for i in indices}
        if hz == "冲突":
            reason = "时间戳冲突，未执行跑库"
        elif hz is not None and (
            not float(hz).is_integer()
            or (planned and planned != {hz})
            or (not planned and hz != 25)
        ):
            reason = f"检测 {hz:g} Hz，当前版本 raw_fs 未匹配，核对支持范围并使用 --tee-set raw_fs=实际值 预览"
        elif len(planned) > 1 or any(rate <= 0 or not rate.is_integer() for rate in planned):
            reason = "raw_fs 配置冲突或无效"
        info["planned_hz"] = next(iter(planned)) if len(planned) == 1 else None
        if not request.dry_run and not reason:
            log = folder / "tee.log"
            logs.append(log)
            try:
                with TemporaryDirectory(dir=output) as temp, log.open("wb") as stream:
                    isolated = Path(temp) / "input"
                    isolated.mkdir()
                    for name in selected_files:
                        target = isolated / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(source / name, target)
                    if {
                        str(p.relative_to(isolated)): file_hash(p)
                        for p in isolated.rglob("*")
                        if p.is_file()
                    } != selected_files:
                        raise ValueError("预检后输入发生变化")
                    command = [argv[0], str(isolated), *argv[2:]]
                    info["executed_argv"] = command
                    process = subprocess.run(
                        command,
                        cwd=Path(argv[0]).parent,
                        stdout=stream,
                        stderr=subprocess.STDOUT,
                        timeout=request.timeout,
                    )
                info["returncode"] = process.returncode
                if process.returncode:
                    reason = f"退出码 {process.returncode}"
                else:
                    reason = _check_log(log, len(argv), len(metadata["algo_fields"]))
            except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
                reason = f"TEE 执行失败: {exc}"
            for key, pattern in zip(("result", "sta"), info["expected"]):
                paths = sorted(folder.rglob(pattern))
                artifacts.extend(paths)
                info[key] = len(paths)
                if key == "sta":
                    try:
                        info["sta_sections"] = {
                            str(p.relative_to(folder)): _sta_sections(p) for p in paths
                        }
                    except (OSError, UnicodeError) as exc:
                        reason = reason or f"sta 文件读取失败: {exc}"
            if not info["result"] and not reason:
                reason = "没有结果 CSV"
            if not reason and indices and log.stat().st_size and info["result"]:
                info["run_hz"] = float(info["executed_argv"][indices[0]])
        info["error"] = reason
        manifest.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf8")
        artifacts.append(manifest)
        items.append(
            ItemResult(
                ItemStatus.FAIL if reason else ItemStatus.OK,
                str(config),
                str(manifest),
                reason=reason,
            )
        )
    return OfflineResult(
        _batch("offline", items, artifacts),
        output,
        tuple(p.stem for p in selected),
        logs=tuple(logs),
    )
