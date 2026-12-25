"""逐测试的运行合同。常规分析、参考配对、同配置复现独立记录。"""

import hashlib
import json
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path

import pandas as pd

from health_tools import __version__
from health_tools.core.alignment import compare_outputs, decimal_value
from health_tools.core.reference_mapping import map_reference
from health_tools.core.sessions import sessionize

REQUIRED = (
    "chip",
    "version",
    "build",
    "channels",
    "scene_switches",
    "format",
    "sample_rate",
    "samples_per_frame",
    "time_base",
    "cadence",
    "invalid_codes",
    "initialization",
    "parameters",
    "input_order",
    "online_source",
)


@dataclass(frozen=True)
class RunManifest:
    schema: int
    software: str
    contract_hash: str
    inputs: dict[str, str]
    outputs: dict[str, str]
    tests: list[dict]


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def _read(root, spec, inputs):
    path = root / spec["file"]
    inputs[spec["file"]] = digest(path)
    return pd.read_csv(
        path,
        skiprows=spec.get("skiprows", 0),
        dtype=str,
        keep_default_na=False,
        encoding="utf-8-sig",
        skip_blank_lines=False,
    )


def _integrity(case, data, segments):
    errors = []
    if not case.get("bounds", {}).get("source"):
        errors.append("缺少起止依据")
    if len(segments) != 1 or segments[0]["reasons"]:
        errors.append("原始顺序不连续")
    else:
        bounds = case.get("bounds", {})
        for key, value in (
            ("first_frame", segments[0]["first_frame"]),
            ("last_frame", segments[0]["last_frame"]),
            ("count", len(data)),
            ("first_time", segments[0]["first_time"]),
            ("last_time", segments[0]["last_time"]),
        ):
            if value is None or decimal_value(bounds.get(key)) != decimal_value(value):
                errors.append(f"边界未知或冲突 {key}")
    if not case.get("session", {}).get("max_gap"):
        errors.append("缺少时间间隔判据")
    return errors


def _gate(case, data, segments):
    actual, target = case.get("actual", {}), case.get("target", {})
    errors = []
    for key in REQUIRED:
        if any(cfg.get(key) in (None, "", {}, []) for cfg in (actual, target)) and not (
            key == "invalid_codes" and actual.get(key) == target.get(key) == []
        ):
            errors.append(f"缺少配置 {key}")
        elif actual[key] != target[key]:
            errors.append(f"配置冲突 {key}")
    if not actual.get("source") or not target.get("source"):
        errors.append("缺少采集或目标配置来源")
    if not isinstance(actual.get("channels"), dict):
        errors.append("未提供启用通道映射")
    else:
        for column, role in actual["channels"].items():
            if not role or column not in data:
                errors.append(f"缺少通道 {column}")
            else:
                values = [decimal_value(v) for v in data[column]]
                if None in values or not any(values):
                    errors.append(f"通道缺样或占位 {column}")
    if actual.get("input_order") != list(data.columns):
        errors.append("输入表头或顺序不符")
    for key in ("sample_rate", "samples_per_frame"):
        if (decimal_value(actual.get(key)) or 0) <= 0:
            errors.append(f"采样配置无效 {key}")
    if not isinstance(actual.get("invalid_codes"), list):
        errors.append("无效码须为列表")
    if actual.get("online_source") != case["alignment"]["online"]["value"]:
        errors.append("在线结果来源列不符")
    return errors + _integrity(case, data, segments)


def _observations(frame, spec):
    return [
        (key, value, i)
        for i, (key, value) in enumerate(zip(frame[spec["key"]], frame[spec["value"]]), 1)
    ]


def _align(case, root, data, segments, inputs, executor):
    spec = case["alignment"]
    reasons = _gate(case, data, segments)
    target = case.get("target", {})
    reuse = spec.get("offline")
    if reuse:
        provenance = reuse.get("provenance", {})
        if (
            not provenance.get("source")
            or provenance.get("target") != target
            or provenance.get("input_hash") != inputs[case["file"]]
        ):
            reasons.append("离线产物来源或配置不符")
    elif executor is None:
        reasons.append("没有可用的目标库执行器")
    if reasons:
        return dict(state="blocked", reasons=reasons, passed=None), []
    protocol = target["cadence"]
    start, stop, step = (protocol[k] for k in ("start", "stop", "step"))
    if not all(type(k) is int for k in (start, stop, step)) or step <= 0 or stop <= start:
        raise ValueError("预期输出协议范围无效")
    online = _observations(data, spec["online"])
    if reuse:
        frame = _read(root, reuse, inputs)
        if inputs[reuse["file"]] != reuse["provenance"].get("output_hash"):
            raise ValueError("离线结果哈希不符")
        offline = _observations(frame, reuse)
    else:
        offline = executor(data.copy(), deepcopy(target))
    result, rows = compare_outputs(
        case["test_id"],
        case["metric"],
        range(start, stop, step),
        online,
        offline,
        invalid_codes=target["invalid_codes"],
        **spec.get("comparison", {}),
    )
    result["state"] = "completed"
    return result, rows


def _trial_conversion(case, root, data, segments, inputs, reference):
    from health_tools.api.convert_workflow import check_rule
    from health_tools.rules.loader import RuleLoader

    spec = case["conversion"]
    chip = RuleLoader.load_chip_rule(spec["chip"])
    if list(data.columns) == chip.columns:
        return {"state": "not_needed", "rows": len(data)}
    if spec.get("confirmed") is not True or spec.get("source_hash") != inputs[case["file"]]:
        raise ValueError("需确认当前源文件的列映射和哈希")
    path = (root / spec["rule"]).resolve()
    inputs[spec["rule"]] = digest(path)
    rule = RuleLoader.load_convert_rule(str(path))
    if rule.target_chip != chip.chip:
        raise ValueError("转换目标芯片冲突")
    mapping = rule.column_mapping or dict(zip(rule.source_columns, rule.target_columns))
    if rule.extra_source:
        raise ValueError("额外文件映射需先单独执行 convert 工作流验证")
    targets = set(mapping.values()) | set(rule.computed)
    if any(k.startswith("REF_RESULT") for k in targets):
        if reference["state"] != "completed" or case["reference"].get("file"):
            raise ValueError("转换依赖尚未确认的同表金标映射")
        if not mapping.get(case["reference"]["column"], "").startswith("REF_RESULT"):
            raise ValueError("规则与已确认的金标来源冲突")
    if any(k.startswith("ALGO_RESULT") for k in targets) and not mapping.get(
        case.get("prediction"), ""
    ).startswith("ALGO_RESULT"):
        raise ValueError("规则与已确认的算法来源冲突")
    trial = check_rule(root / case["file"], rule, chip)
    if trial["rows"] != len(data):
        raise ValueError("试转行数不匹配")
    if rule.forward_fill or rule.expand_repeat:
        starts = {block["source_first"] - 1 for block in trial["row_mapping"]}
        if any(segment["start_row"] not in starts for segment in segments):
            raise ValueError("禁止跨断点填充或展开")
    return dict(state="completed", rule_hash=inputs[spec["rule"]], **trial)


def _record(case, root, inputs, executor, tables):
    test_id = case["test_id"]
    data = _read(root, case, inputs)
    if data.empty:
        raise ValueError("无数据")
    segments = sessionize(data, test_id, **case.get("session", {}))
    tables["segments"].extend(segments)
    result = dict(
        test_id=test_id,
        metric=case["metric"],
        source=case["file"],
        rows=len(data),
        state="completed",
        actual=case.get("actual"),
        target=case.get("target"),
        bounds=case.get("bounds"),
        segments=segments,
        allowed=["diagnosis"],
        reference={"state": "not_requested"},
        alignment={"state": "not_requested"},
    )
    result["integrity_reasons"] = _integrity(case, data, segments)
    result["integrity"] = "unverified"
    if len(segments) > 1 or segments[0]["reasons"]:
        result["integrity"] = "discontinuous"
    elif not result["integrity_reasons"]:
        result["integrity"] = "complete"
    result["columns"] = {k: case.get(k) for k in ("time_column", "prediction", "unit", "time_unit")}
    result["columns"]["reference"] = case.get("reference", {}).get("column")
    result["rule_version"] = case.get("rule_version")
    if case.get("prediction") in data:
        invalid = {decimal_value(v) for v in case.get("invalid_codes", [0])}
        result["valid_outputs"] = sum(
            v is not None and v not in invalid for v in map(decimal_value, data[case["prediction"]])
        )
    if "reference" in case:
        try:
            spec = case["reference"]
            ref = _read(root, spec, inputs) if "file" in spec else data
            summary, rows = map_reference(data, ref, case, spec, segments)
            tables["reference_mapping"].extend(rows)
            summary["state"] = "completed" if summary["samples"] else "insufficient"
            result["reference"] = summary
            if summary["samples"]:
                result["allowed"].append("accuracy")
            if summary["samples"] != len(data):
                result["state"] = "partial"
        except (ValueError, TypeError, KeyError, OSError, ArithmeticError) as exc:
            result.update(state="partial", reference=dict(state="blocked", reason=str(exc)))
    if "conversion" in case:
        try:
            result["conversion"] = _trial_conversion(
                case, root, data, segments, inputs, result["reference"]
            )
            result["allowed"].append("conversion")
        except Exception as exc:
            result.update(state="partial", conversion=dict(state="blocked", reason=str(exc)))
    if "alignment" in case:
        try:
            summary, rows = _align(case, root, data, segments, inputs, executor)
            tables["alignment"].extend(rows)
            result["alignment"] = summary
            if summary["state"] == "completed":
                result["allowed"].append("alignment")
            else:
                result["state"] = "partial"
        except Exception as exc:
            result.update(
                state="partial", alignment=dict(state="blocked", reasons=[str(exc)], passed=None)
            )
    return result


def run_preflight(contract: Path, output: Path, *, executor=None, resume=False):
    """逐测试运行。外部执行器接收数据副本及核实后的目标配置，返回键、值、行号三元组。"""
    contract, output = Path(contract).resolve(), Path(output).resolve()
    root = contract.parent
    spec = json.loads(contract.read_text("utf-8-sig"))
    cases = spec["tests"]
    if not isinstance(cases, list) or not cases:
        raise ValueError("测试列表不能为空")
    if any(not isinstance(case, dict) for case in cases):
        raise ValueError("测试项须为对象")
    ids = [(str(case.get("test_id", "")), str(case.get("metric", ""))) for case in cases]
    from collections import Counter

    occurrences = Counter(ids)
    manifest_path = output / "manifest.json"
    fingerprint = digest(contract)
    if output.exists() and any(output.iterdir()):
        if resume and manifest_path.is_file():
            old = RunManifest(**json.loads(manifest_path.read_text("utf8")))
            if (
                old.schema == 1
                and old.software == __version__
                and old.contract_hash == fingerprint
                and all(digest(root / k) == v for k, v in old.inputs.items())
                and all(digest(output / k) == v for k, v in old.outputs.items())
                and all(t["state"] == "completed" for t in old.tests)
            ):
                return old.tests
        raise ValueError("输出非空或校验不通过，请指定新目录")
    output.mkdir(parents=True, exist_ok=True)
    inputs: dict[str, str] = {}
    tables: dict[str, list] = {name: [] for name in ("segments", "reference_mapping", "alignment")}
    records = []
    for index, case in enumerate(cases):
        before = {name: len(rows) for name, rows in tables.items()}
        try:
            if not all(ids[index]) or occurrences[ids[index]] != 1:
                raise ValueError("测试编号或指标缺失，或组合重复")
            result = _record(case, root, inputs, executor, tables)
        except (ValueError, TypeError, KeyError, OSError, ArithmeticError) as exc:
            result = dict(
                test_id=ids[index][0], metric=ids[index][1], state="failed", reason=str(exc)
            )
        for name, rows in tables.items():
            for row in rows[before[name] :]:
                row["metric"] = case["metric"]
        if result["state"] != "completed":
            result["next_step"] = "核对失败项及来源，保留其他分支结果后按测试重新验证"
        records.append(result)
    for name, rows in tables.items():
        if rows:
            pd.DataFrame(rows).to_csv(output / f"{name}.csv", index=False, encoding="utf-8-sig")
    (output / "preflight.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), "utf8"
    )
    outputs = {p.name: digest(p) for p in output.iterdir() if p.is_file()}
    manifest = RunManifest(1, __version__, fingerprint, inputs, outputs, records)
    manifest_path.write_text(json.dumps(asdict(manifest), ensure_ascii=False, indent=2), "utf8")
    return records
