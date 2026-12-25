"""HRV 输入发现与 RRI 序列读取。

路径通过 YAML 中的 ``path_regex`` 相对 ``--input`` 根目录匹配；文件读取复用
``utils.csv_handler``（CSV/芯片布局）、``rules.loader``（chip/parse 规则）和
``core.parser``（日志正则）。新增输入格式只需在 ``_SOURCE_READERS`` 注册。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from health_tools.core.parser import LogParser
from health_tools.models.rules import ChipRule, HrvInputsRule, HrvSourceRule, ParseRule
from health_tools.rules.loader import RuleLoader
from health_tools.utils.columns import expand_columns
from health_tools.utils.csv_handler import read_csv

MIN_RRI_BEATS = 16


@dataclass
class HrvPairInput:
    """待读取的一条配对输入。"""

    name: str
    category: str
    prealigned_path: Optional[Path] = None
    device_path: Optional[Path] = None
    polar_path: Optional[Path] = None
    device: Optional[HrvSourceRule] = None
    polar: Optional[HrvSourceRule] = None
    prealigned_rule: Optional[HrvInputsRule] = None
    device_column: str = "device"
    polar_column: str = "polar_raw"
    polar_base_column: str = "polar_base"
    use_polar_base: bool = False
    device_label: str = ""
    polar_label: str = ""
    warnings: List[str] = field(default_factory=list)


def discover_hrv_inputs(source: Path, inputs: HrvInputsRule) -> List[HrvPairInput]:
    """按路径正则发现输入，并在 separate 模式下按命名捕获组配对。"""
    source = Path(source)
    files = _candidate_files(source)
    if inputs.mode == "prealigned":
        return _discover_prealigned(files, inputs)
    return _discover_separate(files, inputs)


def _candidate_files(source: Path) -> List[Tuple[str, Path]]:
    if source.is_file():
        return [(source.name, source)]
    if not source.is_dir():
        raise ValueError(f"输入路径不存在: {source}")
    return [
        (path.relative_to(source).as_posix(), path)
        for path in sorted(source.rglob("*"))
        if path.is_file()
    ]


def _search(pattern: str, text: str):
    import re

    return re.search(pattern, text)


def _discover_prealigned(
    files: Sequence[Tuple[str, Path]], inputs: HrvInputsRule
) -> List[HrvPairInput]:
    records: List[HrvPairInput] = []
    seen: Dict[str, str] = {}
    for relative, path in files:
        match = _search(inputs.path_regex, relative)
        if match is None:
            continue
        name = (match.groupdict().get(inputs.name_group) or path.stem).strip()
        if not name:
            continue
        if name in seen:
            raise ValueError(f"路径正则产生重复记录名 '{name}': {seen[name]} / {relative}")
        seen[name] = relative
        records.append(
            HrvPairInput(
                name=name,
                category=_category(match, inputs, name),
                prealigned_path=path,
                prealigned_rule=inputs,
                device_column=inputs.device_column,
                polar_column=inputs.polar_column,
                polar_base_column=inputs.polar_base_column,
                use_polar_base=inputs.use_polar_base,
                device_label=relative,
                polar_label=relative,
            )
        )
    if not records:
        raise ValueError(f"未找到匹配 path_regex 的文件: {inputs.path_regex}")
    return records


def _discover_separate(
    files: Sequence[Tuple[str, Path]], inputs: HrvInputsRule
) -> List[HrvPairInput]:
    if not inputs.device or not inputs.polar:
        raise ValueError("separate 模式必须声明 device 和 polar")
    device_files = _collect_side(files, inputs.device, inputs.pair_key, "device")
    polar_files = _collect_side(files, inputs.polar, inputs.pair_key, "polar")
    missing = sorted(set(device_files) ^ set(polar_files))
    if missing:
        details = []
        for key in missing:
            side = "device" if key in device_files else "polar"
            details.append(f"{key}: 缺少 {side}")
        raise ValueError("device/polar 配对不完整: " + "；".join(details))
    records: List[HrvPairInput] = []
    for key in sorted(device_files, key=_natural_key):
        relative_device, device_path, device_match, device_source = device_files[key]
        relative_polar, polar_path, polar_match, polar_source = polar_files[key]
        records.append(
            HrvPairInput(
                name=key,
                category=_category(device_match or polar_match, inputs, key),
                device_path=device_path,
                polar_path=polar_path,
                device=device_source,
                polar=polar_source,
                device_label=relative_device,
                polar_label=relative_polar,
            )
        )
    if not records:
        raise ValueError("未找到匹配 device/polar path_regex 的文件")
    return records


def _collect_side(
    files: Sequence[Tuple[str, Path]],
    sources: Sequence[HrvSourceRule],
    pair_key: str,
    side: str,
) -> Dict[str, Tuple[str, Path, Any, HrvSourceRule]]:
    matched: Dict[str, Tuple[str, Path, Any, HrvSourceRule]] = {}
    for source in sources:
        for relative, path in files:
            match = _search(source.path_regex, relative)
            if match is None:
                continue
            group = match.groupdict().get(pair_key)
            if not group:
                raise ValueError(f"{side} 路径缺少配对捕获组 '{pair_key}': {relative}")
            if group in matched:
                raise ValueError(
                    f"{side} 配对键 '{group}' 匹配到多个文件: " f"{matched[group][0]} / {relative}"
                )
            matched[group] = (relative, path, match, source)
    return matched


def _category(match, inputs: HrvInputsRule, name: str) -> str:
    if inputs.category_group and match is not None:
        group = match.groupdict().get(inputs.category_group)
        if group:
            return group
    return name.split("_", 1)[0] if "_" in name else "数据"


def _natural_key(value: str):
    parts = []
    for chunk in value.replace("-", "_").split("_"):
        parts.append((0, int(chunk)) if chunk.isdigit() else (1, chunk))
    return parts


def load_pair_sequences(
    record: HrvPairInput, events: Optional[dict] = None
) -> Tuple[np.ndarray, np.ndarray, List[str]]:
    """读取一条记录的 Device/Polar RRI 序列。"""
    warnings: List[str] = []
    if events is None:
        events = {}
    if record.prealigned_path is not None:
        device, polar, read_warnings = _read_prealigned(record, events)
        warnings.extend(read_warnings)
    else:
        assert record.device is not None and record.polar is not None
        assert record.device_path is not None and record.polar_path is not None
        device, device_warnings = _read_source(
            record.device_path, record.device, events.setdefault("device", [])
        )
        polar, polar_warnings = _read_source(
            record.polar_path, record.polar, events.setdefault("polar", [])
        )
        warnings.extend(device_warnings)
        warnings.extend(polar_warnings)
    if len(device) < MIN_RRI_BEATS or len(polar) < MIN_RRI_BEATS:
        raise ValueError(
            f"{record.name} 的有效 RRI 不足 {MIN_RRI_BEATS} 拍"
            f"（device={len(device)}, polar={len(polar)}）"
        )
    return device, polar, warnings


def _read_prealigned(
    record: HrvPairInput, events: dict
) -> Tuple[np.ndarray, np.ndarray, List[str]]:
    assert record.prealigned_path is not None
    _, frame = read_csv(record.prealigned_path)
    columns = {str(column) for column in frame.columns}
    warnings: List[str] = []
    if record.device_column not in columns:
        raise ValueError(
            f"{record.name} 的预对齐 CSV 缺少设备列 '{record.device_column}'；现有列: "
            + ", ".join(sorted(columns))
        )
    polar_column = record.polar_column
    if record.use_polar_base and record.polar_base_column in columns:
        polar_column = record.polar_base_column
    elif record.use_polar_base:
        warnings.append(f"{record.name} 缺少 {record.polar_base_column} 列，回退到 {polar_column}")
    if polar_column not in columns:
        raise ValueError(
            f"{record.name} 的预对齐 CSV 缺少 Polar 列 '{polar_column}'；现有列: "
            + ", ".join(sorted(columns))
        )
    inputs = record.prealigned_rule or HrvInputsRule()
    device = _collect_events(
        frame,
        [record.device_column],
        HrvSourceRule(
            interval_unit=inputs.device_unit,
            timestamp_column=inputs.device_timestamp,
            timestamp_unit=inputs.timestamp_unit,
        ),
        events.setdefault("device", []),
    )
    polar = _collect_events(
        frame,
        [polar_column],
        HrvSourceRule(
            interval_unit=inputs.polar_unit,
            timestamp_column=inputs.polar_timestamp,
            timestamp_unit=inputs.timestamp_unit,
        ),
        events.setdefault("polar", []),
    )
    left, right = events["device"], events["polar"]
    paired = np.array([not a["reason"] and not b["reason"] for a, b in zip(left, right)])
    device = device[paired[[not event["reason"] for event in left]]]
    polar = polar[paired[[not event["reason"] for event in right]]]
    for a, b, valid in zip(left, right, paired):
        if not valid:
            a["reason"] = a["reason"] or "对侧无效"
            b["reason"] = b["reason"] or "对侧无效"
    return device, polar, warnings


def _read_source(path: Path, source: HrvSourceRule, events: list) -> Tuple[np.ndarray, List[str]]:
    reader = _SOURCE_READERS.get(source.format)
    if reader is None:
        raise ValueError(f"不支持的 HRV 输入格式: {source.format}")
    return reader(path, source, events)


def _read_csv_source(
    path: Path, source: HrvSourceRule, events: list
) -> Tuple[np.ndarray, List[str]]:
    header_row = source.header_row or 1
    layout = ChipRule(
        chip="hrv-csv",
        csv={
            "header_row": header_row,
            "data_start_row": source.data_start_row or header_row + 1,
            "delimiter": source.delimiter or ",",
            "encoding": source.encoding or "utf-8",
        },
        columns=[],
    )
    _, frame = read_csv(path, layout, auto_detect_encoding=source.encoding is None)
    return _extract_frame_rri(frame, source, {}, events)


def _read_chip_source(
    path: Path, source: HrvSourceRule, events: list
) -> Tuple[np.ndarray, List[str]]:
    if not source.chip:
        raise ValueError("chip 格式必须指定 chip 型号")
    chip_rule = RuleLoader.load_chip_rule(source.chip)
    config = dict(chip_rule.rri or {})
    header_row = source.header_row or int(config.get("header_row", 1) or 1)
    layout = ChipRule(
        chip=chip_rule.chip,
        csv={
            "header_row": header_row,
            "data_start_row": source.data_start_row
            or int(config.get("data_start_row", header_row + 1) or header_row + 1),
            "delimiter": source.delimiter or str(config.get("delimiter", ",") or ","),
            "encoding": source.encoding or str(config.get("encoding", "utf-8") or "utf-8"),
        },
        columns=[],
    )
    _, frame = read_csv(path, layout, auto_detect_encoding=source.encoding is None)
    return _extract_frame_rri(frame, source, config, events)


def _extract_frame_rri(
    frame, source: HrvSourceRule, defaults: Dict[str, Any], events: list
) -> Tuple[np.ndarray, List[str]]:

    warnings: List[str] = []
    columns = list(source.rri_columns)
    if not columns:
        chip_columns = defaults.get("columns") or []
        if isinstance(chip_columns, str):
            chip_columns = [chip_columns]
        columns = expand_columns([str(column) for column in chip_columns])
    if not columns and source.rri_name:
        if source.rri_name in frame.columns:
            columns = [source.rri_name]
        else:
            expanded = [f"{source.rri_name}[{index}]" for index in range(4)]
            columns = [column for column in expanded if column in frame.columns]
    if not columns:
        raise ValueError("未配置 rri_columns 或 rri_name")
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError(
            f"CSV 缺少 RRI 列: {', '.join(missing)}；现有列: "
            + ", ".join(str(column) for column in frame.columns)
        )
    valid_column = source.valid_column or defaults.get("valid_column")
    valid_column = str(valid_column) if valid_column else None
    if valid_column and valid_column not in frame.columns:
        warnings.append(f"缺少有效拍数列 {valid_column}，按全部 RRI 列读取")
        valid_column = None
    frame_column = source.frame_column or defaults.get("frame_column")
    frame_column = str(frame_column) if frame_column else None
    sample_rate = source.sample_rate or defaults.get("sample_rate")
    if sample_rate is not None:
        sample_rate = float(sample_rate)
    if source.format == "chip":
        if not frame_column:
            raise ValueError("chip 帧流需要 frame_column（可在芯片规则 rri 段或来源中配置）")
        if sample_rate is None:
            raise ValueError("chip 帧流需要 sample_rate（可在芯片规则 rri 段或来源中配置）")
    if source.phase is not None and sample_rate is None:
        warnings.append("配置了 phase 但没有 sample_rate，忽略 phase")
        phase = None
    else:
        phase = source.phase
    selected = _filter_by_sample_rate(
        frame,
        columns,
        valid_column=valid_column,
        frame_column=frame_column,
        sample_rate=sample_rate,
        phase=phase,
        warnings=warnings,
    )
    values = _collect_events(
        frame, columns, source, events, valid_column, active_rows=selected.index
    )
    _warn_range(events, warnings)
    return values, warnings


def _filter_by_sample_rate(
    frame,
    rri_columns: Sequence[str],
    *,
    valid_column: Optional[str],
    frame_column: Optional[str],
    sample_rate: Optional[float],
    phase: Optional[int],
    warnings: List[str],
):
    import pandas as pd

    if sample_rate is None:
        return frame
    rate = int(round(float(sample_rate)))
    if rate < 1:
        raise ValueError("sample_rate 必须大于 0")
    if not frame_column or frame_column not in frame.columns:
        if phase is not None:
            warnings.append("没有 frame_column，无法按 phase 过滤")
        return frame
    if phase is None:
        phase = _infer_phase(frame, rri_columns, valid_column, frame_column, rate)
    numeric_frame = pd.to_numeric(frame[frame_column], errors="coerce")
    valid_rows = numeric_frame.notna()
    mask = pd.Series(False, index=frame.index)
    mask.loc[valid_rows] = numeric_frame.loc[valid_rows].astype("int64") % rate == int(phase)
    selected = frame.loc[mask]
    if selected.empty:
        raise ValueError(f"按 sample_rate={rate}、phase={phase} 过滤后没有数据")
    return selected


def _infer_phase(
    frame,
    rri_columns: Sequence[str],
    valid_column: Optional[str],
    frame_column: str,
    sample_rate: int,
) -> int:
    import pandas as pd

    frames = pd.to_numeric(frame[frame_column], errors="coerce")
    series = {
        column: pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype=float)
        for column in rri_columns
    }
    valid_series = (
        pd.to_numeric(frame[valid_column], errors="coerce").to_numpy(dtype=float)
        if valid_column
        else np.full(len(frame), len(rri_columns), dtype=float)
    )
    counts: Counter[int] = Counter()
    previous: Optional[Tuple[Any, ...]] = None
    for index in range(len(frame)):
        frame_value = frames.iloc[index]
        if pd.isna(frame_value):
            continue
        valid = 0 if pd.isna(valid_series[index]) else int(valid_series[index])
        valid = max(0, min(valid, len(rri_columns)))
        signature: Tuple[Any, ...] = tuple(
            None if np.isnan(series[column][index]) else series[column][index]
            for column in rri_columns
        ) + (valid,)
        if previous is not None and signature != previous:
            counts[int(frame_value) % sample_rate] += 1
        previous = signature
    if not counts:
        raise ValueError("无法从帧号推断 RRI 发布相位；请显式配置 phase")
    return int(counts.most_common(1)[0][0])


def _collect_events(
    frame,
    columns: Sequence[str],
    source: HrvSourceRule,
    events: list,
    valid_column: Optional[str] = None,
    contact=None,
    active_rows=None,
) -> np.ndarray:
    import pandas as pd

    if source.timestamp_column and source.timestamp_column not in frame:
        raise ValueError(f"缺少 HRV 时间列 {source.timestamp_column}")
    anchors = (
        pd.to_numeric(frame[source.timestamp_column], errors="coerce")
        if source.timestamp_column
        else None
    )
    units = {"s": 1000, "ms": 1, "us": 0.001}
    values = frame[list(columns)].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    accepted = []
    seen = set()
    for i, row in enumerate(values):
        valid = len(columns)
        if valid_column:
            try:
                valid = max(0, int(float(frame[valid_column].iloc[i])))
            except (TypeError, ValueError, OverflowError):
                valid = 0
        anchor = None
        if anchors is not None and np.isfinite(anchors.iloc[i]):
            anchor = float(anchors.iloc[i]) * units[source.timestamp_unit]
        for j, col in enumerate(columns):
            value = row[j] * units[source.interval_unit]
            reason = ""
            if active_rows is not None and frame.index[i] not in active_rows:
                reason = "非发布相位"
            elif contact is not None and not contact.iloc[i]:
                reason = "接触中断"
            elif j >= valid:
                reason = "无效槽"
            elif not np.isfinite(value) or value <= 0:
                reason = "无效间期"
            elif not source.rr_min_ms <= value <= source.rr_max_ms:
                reason = "超出间期范围"
            elif anchor is not None and (anchor, col, value) in seen:
                reason = "重复上报"
            if not reason:
                accepted.append(value)
                if anchor is not None:
                    seen.add((anchor, col, value))
            events.append(
                dict(
                    row=int(frame.index[i]) + 1,
                    column=col,
                    raw=frame[col].iloc[i],
                    unit=source.interval_unit,
                    anchor_ms=anchor,
                    reason=reason,
                )
            )
    return np.asarray(accepted, dtype=float)


def _read_log_source(
    path: Path, source: HrvSourceRule, events: list
) -> Tuple[np.ndarray, List[str]]:
    rule = _log_parse_rule(source)
    frame = LogParser(rule).parse_file(path, encoding=source.encoding or "utf-8")
    if frame is None or frame.empty:
        raise ValueError(f"日志未匹配到任何记录: {path}")
    if not source.rri_column:
        raise ValueError("log 格式必须配置 rri_column")
    if source.rri_column not in frame.columns:
        raise ValueError(
            f"日志解析结果缺少 RRI 列 '{source.rri_column}'；现有列: "
            + ", ".join(str(column) for column in frame.columns)
        )
    warnings: List[str] = []
    mask = None
    selected = frame
    if source.contact_column:
        if source.contact_column not in frame.columns:
            warnings.append(f"缺少接触列 {source.contact_column}，未执行接触过滤")
        elif source.contact_values:
            values = {str(value).strip() for value in source.contact_values}
            mask = frame[source.contact_column].astype(str).str.strip().isin(values)
            selected = frame.loc[mask]
    if selected.empty:
        raise ValueError(f"日志按接触条件过滤后没有数据: {path}")
    values = _collect_events(frame, [source.rri_column], source, events, contact=mask)
    _warn_range(events, warnings)
    return values, warnings


def _log_parse_rule(source: HrvSourceRule) -> ParseRule:
    if source.parse is not None:
        return source.parse
    if source.parse_rule:
        name = source.parse_rule
        if not name.endswith((".yaml", ".yml")):
            name += ".yaml"
        return RuleLoader.load_parse_rule(name)
    if source.regex and source.columns:
        return ParseRule(regex=source.regex, columns=source.columns)
    raise ValueError("log 格式需要 parse、parse_rule 或 regex+columns")


def _warn_range(events: list, warnings: List[str]) -> None:
    rejected = sum(event["reason"] == "超出间期范围" for event in events)
    if rejected:
        warnings.append(f"RRI 范围剔除 {rejected} 拍")


_SOURCE_READERS: Dict[str, Callable[[Path, HrvSourceRule, list], Tuple[np.ndarray, List[str]]]] = {
    "csv": _read_csv_source,
    "chip": _read_chip_source,
    "log": _read_log_source,
}
