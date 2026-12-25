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


def _pick(root, pattern, explicit):
    matches = [explicit.resolve()] if explicit else discover(root, pattern)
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
    if not value:
        raise RequestValidationError("TEE 参数不能为空")
    return value


def build_arguments(request: OfflineRequest, config: Path, output: Path):
    root = request.tool_root
    exe = _pick(root, "TEE_Algorithm.exe", request.tee_exe)
    net = _pick(root, "goodix_spo2_net*.c", request.tee_net)
    debug = _pick(root, "debug_para*.txt", request.tee_debug)
    debug_items = [
        line.strip().split("=", 1)
        for line in _read(debug).splitlines()
        if "=" in line and not line.strip().startswith(("#", "//"))
    ]
    algo_items = re.findall(r"\.([A-Za-z0-9_]+)\s*=\s*([^,]+),", _read(config))
    if len(debug_items) != 35 or len(algo_items) != 33:
        raise RequestValidationError(
            f"调试及算法字段应为 35/33，实际 {len(debug_items)}/{len(algo_items)}"
        )
    fields = [(key.strip(), _scalar(value)) for key, value in debug_items + algo_items]
    overrides = {} if request.tee_raw else {key: str(value) for key, value in _UI.items()}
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
    return argv + [value for _, value in fields]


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
    plans = [(p, output / p.stem, build_arguments(request, p, output / p.stem)) for p in selected]
    if any(folder.exists() for _, folder, _ in plans):
        raise RequestValidationError("版本输出目录已存在，请指定新目录")
    items, artifacts, logs = [], [], []
    source = request.input_path.resolve()
    originals = {str(p.relative_to(source)): file_hash(p) for p in source.rglob("*") if p.is_file()}
    for config, folder, argv in plans:
        ctx.check_cancelled("run")
        folder.mkdir(parents=True, exist_ok=False)
        manifest = folder / "tee.json"
        info = {
            "argv": argv,
            "config": str(config),
            "config_sha256": file_hash(config),
            "exe_sha256": file_hash(Path(argv[0])),
            "net_sha256": file_hash(Path(argv[3])),
            "inputs": originals,
            "dry_run": request.dry_run,
            "expected": ["*_result.csv", "sta_performance*.csv"],
        }
        reason = ""
        if not request.dry_run:
            log = folder / "tee.log"
            logs.append(log)
            try:
                with TemporaryDirectory(dir=output) as temp, log.open("wb") as stream:
                    isolated = Path(temp) / "input"
                    shutil.copytree(source, isolated)
                    if {
                        str(p.relative_to(isolated)): file_hash(p)
                        for p in isolated.rglob("*")
                        if p.is_file()
                    } != originals:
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
