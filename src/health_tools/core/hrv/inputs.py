"""HRV 输入发现与 RRI 序列读取。

支持三类声明：

1. ``mode: prealigned``：一个 CSV 同时包含 Device 与 Polar 的 RRI 列；
2. ``mode: separate`` + ``format: csv``：设备或 Polar 是自定义 CSV，指定 RRI 列名；
3. ``mode: separate`` + ``format: chip`` / ``polar_txt`` / ``log``：芯片帧流、
   Polar HR txt 或任意日志正则。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .models import HrvInputs, HrvSource

MIN_RRI_BEATS = 16


def decode_hashu(text: str) -> str:
    """解码 ``#U5218`` 形式的名称。"""
    return re.sub(r"#U([0-9A-Fa-f]{4})", lambda match: chr(int(match.group(1), 16)), text)


@dataclass
class HrvPairInput:
    """待读取的一条配对输入。"""

    name: str
    category: str
    prealigned_path: Optional[Path] = None
    device_path: Optional[Path] = None
    polar_path: Optional[Path] = None
    device: Optional[HrvSource] = None
    polar: Optional[HrvSource] = None
    polar_base_column: Optional[str] = None
    device_label: str = ""
    polar_label: str = ""
    warnings: List[str] = field(default_factory=list)


def discover_hrv_inputs(source: Path, inputs: HrvInputs) -> List[HrvPairInput]:
    """根据声明发现待分析记录。"""
    source = Path(source)
    if inputs.mode == "prealigned":
        records = _discover_prealigned(source, inputs)
        attach_prealigned_columns(records, inputs)
        return records
    return _discover_separate(source, inputs)


def _discover_prealigned(source: Path, inputs: HrvInputs) -> List[HrvPairInput]:
    if source.is_file():
        paths = [source]
        root = source.parent
    elif source.is_dir():
        root = source
        paths = sorted(path for path in source.glob(inputs.glob) if path.is_file())
    else:
        raise ValueError(f"输入路径不存在: {source}")
    if not paths:
        raise ValueError(f"未找到匹配 {inputs.glob} 的预对齐 CSV: {source}")
    records: List[HrvPairInput] = []
    for path in paths:
        stem = path.stem
        if inputs.name_suffix and stem.endswith(inputs.name_suffix):
            stem = stem[: -len(inputs.name_suffix)]
        name = decode_hashu(stem) or path.stem
        records.append(
            HrvPairInput(
                name=name,
                category=_category(name),
                prealigned_path=path,
                device_label=_relative_label(path, root),
                polar_label=_relative_label(path, root),
            )
        )
    return records


def _discover_separate(source: Path, inputs: HrvInputs) -> List[HrvPairInput]:
    root = source if source.is_dir() else source.parent
    if not root.exists():
        raise ValueError(f"输入路径不存在: {root}")
    records: List[HrvPairInput] = []
    for pair in inputs.pairs:
        device_path = _resolve_source(root, pair.device, pair.name, "device")
        polar_path = _resolve_source(root, pair.polar, pair.name, "polar")
        name = decode_hashu(pair.name) or pair.name
        records.append(
            HrvPairInput(
                name=name,
                category=_category(name),
                device_path=device_path,
                polar_path=polar_path,
                device=pair.device,
                polar=pair.polar,
                device_label=_relative_label(device_path, root),
                polar_label=_relative_label(polar_path, root),
            )
        )
    return records


def _resolve_source(root: Path, spec: HrvSource, name: str, side: str) -> Path:
    if spec.path:
        path = Path(spec.path)
        if not path.is_absolute():
            path = root / path
        if not path.exists():
            raise ValueError(f"{name} 的 {side} 文件不存在: {path}")
        if not path.is_file():
            raise ValueError(f"{name} 的 {side} 路径不是文件: {path}")
        return path
    if spec.glob:
        matches = sorted(path for path in root.glob(spec.glob) if path.is_file())
        if not matches:
            raise ValueError(f"{name} 的 {side} 未匹配到文件: {spec.glob}")
        if len(matches) > 1:
            names = ", ".join(path.name for path in matches[:5])
            raise ValueError(
                f"{name} 的 {side} 匹配到多个文件（{len(matches)}）: {names}；请使用 path 或更精确的 glob"
            )
        return matches[0]
    raise ValueError(f"{name} 的 {side} 必须提供 path 或 glob")


def load_pair_sequences(
    record: HrvPairInput,
    *,
    chip_name: Optional[str] = None,
) -> Tuple[np.ndarray, np.ndarray, List[str]]:
    """读取一条记录的 Device/Polar RRI 序列。"""
    warnings: List[str] = []
    if record.prealigned_path is not None:
        device, polar, read_warnings = _read_prealigned(record.prealigned_path, record)
        warnings.extend(read_warnings)
    else:
        assert record.device is not None and record.polar is not None
        assert record.device_path is not None and record.polar_path is not None
        device, device_warnings = _read_side(
            record.device_path,
            record.device,
            chip_name=chip_name,
            side="device",
            name=record.name,
        )
        polar, polar_warnings = _read_side(
            record.polar_path,
            record.polar,
            chip_name=chip_name,
            side="polar",
            name=record.name,
        )
        warnings.extend(device_warnings)
        warnings.extend(polar_warnings)
    if len(device) < MIN_RRI_BEATS or len(polar) < MIN_RRI_BEATS:
        raise ValueError(
            f"{record.name} 的有效 RRI 不足 {MIN_RRI_BEATS} 拍"
            f"（device={len(device)}, polar={len(polar)}）"
        )
    return device, polar, warnings


def _read_prealigned(path: Path, record: HrvPairInput) -> Tuple[np.ndarray, np.ndarray, List[str]]:
    import pandas as pd

    frame = pd.read_csv(path)
    warnings: List[str] = []
    columns = {str(column) for column in frame.columns}
    if record.device is None:
        # 预对齐模式使用规则中的列名；由调用方在 HrvPairInput 上注入。
        raise ValueError(f"{record.name} 缺少预对齐列声明")
    device_column = record.device.rri_name
    polar_column = record.polar.rri_name if record.polar else ""
    if device_column not in columns:
        raise ValueError(
            f"{record.name} 的预对齐 CSV 缺少设备列 '{device_column}'；现有列: "
            + ", ".join(sorted(columns))
        )
    if record.polar_base_column and record.polar_base_column in columns:
        polar_column = record.polar_base_column
    elif record.polar_base_column and polar_column not in columns:
        warnings.append(f"{record.name} 缺少 {record.polar_base_column} 列，回退到 {polar_column}")
    if polar_column not in columns:
        raise ValueError(
            f"{record.name} 的预对齐 CSV 缺少 Polar 列 '{polar_column}'；现有列: "
            + ", ".join(sorted(columns))
        )
    device = pd.to_numeric(frame[device_column], errors="coerce").dropna().to_numpy(dtype=float)
    polar = pd.to_numeric(frame[polar_column], errors="coerce").dropna().to_numpy(dtype=float)
    return device, polar, warnings


def _read_side(
    path: Path,
    spec: HrvSource,
    *,
    chip_name: Optional[str],
    side: str,
    name: str,
) -> Tuple[np.ndarray, List[str]]:
    if spec.format == "csv":
        return _read_custom_csv(path, spec, side=side, name=name)
    if spec.format == "chip":
        return _read_chip_frames(path, spec, chip_name=chip_name, side=side, name=name)
    if spec.format == "polar_txt":
        return _read_polar_txt(path, spec, side=side, name=name)
    if spec.format == "log":
        return _read_log_rri(path, spec, side=side, name=name)
    raise ValueError(f"{name} 的 {side} 不支持格式: {spec.format}")


def _read_custom_csv(
    path: Path, spec: HrvSource, *, side: str, name: str
) -> Tuple[np.ndarray, List[str]]:
    import pandas as pd

    warnings: List[str] = []
    frame = pd.read_csv(path, delimiter=spec.delimiter, encoding=spec.encoding)
    columns = [str(column) for column in frame.columns]
    rri_columns = list(spec.rri_columns)
    if not rri_columns:
        if spec.rri_name not in columns:
            raise ValueError(
                f"{name} 的 {side} CSV 缺少 RRI 列 '{spec.rri_name}'；现有列: " + ", ".join(columns)
            )
        rri_columns = [spec.rri_name]
    missing = [column for column in rri_columns if column not in columns]
    if missing:
        raise ValueError(
            f"{name} 的 {side} CSV 缺少 RRI 列: {', '.join(missing)}；现有列: " + ", ".join(columns)
        )
    valid_column = spec.valid_column if spec.valid_column in columns else None
    frame_column = spec.frame_column if spec.frame_column in columns else None
    selected = _filter_by_sample_rate(
        frame,
        rri_columns,
        valid_column=valid_column,
        frame_column=frame_column,
        sample_rate=spec.sample_rate,
        phase=spec.phase,
        warnings=warnings,
        label=f"{name} 的 {side}",
    )
    values = _collect_rri_values(selected, rri_columns, valid_column)
    if len(values) == 0:
        raise ValueError(f"{name} 的 {side} CSV 未读取到有效 RRI")
    return _filter_range(values, spec, warnings, f"{name} 的 {side}"), warnings


def _read_chip_frames(
    path: Path,
    spec: HrvSource,
    *,
    chip_name: Optional[str],
    side: str,
    name: str,
) -> Tuple[np.ndarray, List[str]]:
    import pandas as pd

    warnings: List[str] = []
    chip = spec.chip or chip_name
    header_row = spec.header_row
    delimiter = spec.delimiter
    encoding = spec.encoding
    chip_sample_rate: Optional[float] = None
    if chip:
        from health_tools.rules.loader import RuleLoader

        chip_rule = RuleLoader.load_chip_rule(chip)
        csv_config = chip_rule.csv or {}
        if header_row is None:
            header_row = int(csv_config.get("header_row", 1) or 1)
        delimiter = str(csv_config.get("delimiter", delimiter) or delimiter)
        encoding = str(csv_config.get("encoding", encoding) or encoding)
        chip_sample_rate = _chip_sample_rate(chip_rule)
    if header_row is None:
        header_row = 1
    frame = pd.read_csv(
        path,
        skiprows=max(header_row - 1, 0),
        header=0,
        delimiter=delimiter,
        encoding=encoding,
    )
    columns = [str(column) for column in frame.columns]
    if spec.frame_column not in columns:
        raise ValueError(
            f"{name} 的 {side} 芯片帧流缺少帧号列 '{spec.frame_column}'；现有列: "
            + ", ".join(columns)
        )
    configured_columns = list(spec.rri_columns)
    if configured_columns:
        missing = [column for column in configured_columns if column not in columns]
        if missing:
            raise ValueError(
                f"{name} 的 {side} 芯片帧流缺少 RRI 列: {', '.join(missing)}；现有列: "
                + ", ".join(columns)
            )
        rri_columns = configured_columns
    elif spec.rri_name in columns:
        rri_columns = [spec.rri_name]
    else:
        rri_columns = [f"rri[{index}]" for index in range(4)]
    rri_columns = [column for column in rri_columns if column in columns]
    if not rri_columns:
        raise ValueError(f"{name} 的 {side} 芯片帧流未找到 RRI 列；请配置 rri_columns 或 rri_name")
    valid_column = spec.valid_column if spec.valid_column in columns else None
    sample_rate = spec.sample_rate or chip_sample_rate or 25.0
    selected = _filter_by_sample_rate(
        frame,
        rri_columns,
        valid_column=valid_column,
        frame_column=spec.frame_column,
        sample_rate=sample_rate,
        phase=spec.phase,
        warnings=warnings,
        label=f"{name} 的 {side}",
    )
    values = _collect_rri_values(selected, rri_columns, valid_column)
    if len(values) == 0:
        raise ValueError(f"{name} 的 {side} 芯片帧流未读取到有效 RRI")
    return _filter_range(values, spec, warnings, f"{name} 的 {side}"), warnings


def _chip_sample_rate(chip_rule: Any) -> Optional[float]:
    factory_config = getattr(chip_rule, "factory_config", {}) or {}
    value = factory_config.get("sample_rate")
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _filter_by_sample_rate(
    frame: Any,
    rri_columns: Sequence[str],
    *,
    valid_column: Optional[str],
    frame_column: Optional[str],
    sample_rate: Optional[float],
    phase: Optional[int],
    warnings: List[str],
    label: str,
) -> Any:
    """按芯片发布相位过滤重复帧，避免同一个 RRI 包被重复读取。"""
    import pandas as pd

    if sample_rate is None:
        if phase is not None:
            warnings.append(f"{label} 配置了 phase 但没有 sample_rate，忽略 phase")
        return frame
    rate = int(round(float(sample_rate)))
    if rate < 1:
        raise ValueError(f"{label} 的 sample_rate 必须大于 0")
    if frame_column is None:
        if phase is not None:
            warnings.append(f"{label} 没有 frame_column，无法按 phase 过滤")
        return frame
    if phase is None:
        phase = _infer_phase(frame, rri_columns, valid_column, frame_column, rate, label)
    numeric_frame = pd.to_numeric(frame[frame_column], errors="coerce")
    valid_rows = numeric_frame.notna()
    mask = pd.Series(False, index=frame.index)
    mask.loc[valid_rows] = numeric_frame.loc[valid_rows].astype("int64") % rate == int(phase)
    selected = frame.loc[mask]
    if selected.empty:
        raise ValueError(f"{label} 按 sample_rate={rate}、phase={phase} 过滤后没有数据")
    return selected


def _infer_phase(
    frame: Any,
    rri_columns: Sequence[str],
    valid_column: Optional[str],
    frame_column: str,
    sample_rate: int,
    label: str,
) -> int:
    import pandas as pd

    frames = pd.to_numeric(frame[frame_column], errors="coerce")
    counts: Counter[int] = Counter()
    previous: Optional[Tuple[Any, ...]] = None
    for row_index in range(len(frame)):
        frame_value = frames.iloc[row_index]
        if pd.isna(frame_value):
            continue
        valid = _row_valid(frame, row_index, valid_column, len(rri_columns))
        signature: Tuple[Any, ...] = tuple(
            _cell_number(frame, row_index, column) for column in rri_columns
        ) + (valid,)
        if previous is not None and signature != previous:
            counts[int(frame_value) % sample_rate] += 1
        previous = signature
    if not counts:
        raise ValueError(
            f"{label} 无法从帧号推断 RRI 发布相位；请显式配置 phase，"
            "或确认 RRI 包确实按固定帧相位发布"
        )
    return int(counts.most_common(1)[0][0])


def _cell_number(frame: Any, row_index: int, column: str) -> Any:
    value = frame.iloc[row_index][column]
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number


def _row_valid(frame: Any, row_index: int, valid_column: Optional[str], count: int) -> int:
    if valid_column is None:
        return count
    try:
        valid = int(float(frame.iloc[row_index][valid_column]))
    except (TypeError, ValueError):
        return 0
    return max(0, min(valid, count))


def _collect_rri_values(
    frame: Any, rri_columns: Sequence[str], valid_column: Optional[str]
) -> np.ndarray:
    import pandas as pd

    series = {
        column: pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype=float)
        for column in rri_columns
    }
    values: List[float] = []
    for row_index in range(len(frame)):
        valid = _row_valid(frame, row_index, valid_column, len(rri_columns))
        for column in rri_columns[:valid]:
            value = series[column][row_index]
            if np.isfinite(value) and value > 0:
                values.append(float(value))
    return np.asarray(values, dtype=float)


def _read_polar_txt(
    path: Path, spec: HrvSource, *, side: str, name: str
) -> Tuple[np.ndarray, List[str]]:
    warnings: List[str] = []
    values: List[float] = []
    rejected_contact = 0
    rejected_range = 0
    with path.open("r", encoding=spec.encoding, errors="replace") as handle:
        for raw in handle:
            line = raw.replace("\x00", "").strip()
            if not line or line.startswith("#") or line.startswith("HR"):
                continue
            parts = [item.strip() for item in line.split(",")]
            if len(parts) < 4:
                continue
            try:
                value = float(parts[1])
                contact = int(float(parts[3]))
            except ValueError:
                continue
            if spec.contact_filter and contact != 1:
                rejected_contact += 1
                continue
            if not (spec.rr_min_ms <= value <= spec.rr_max_ms):
                rejected_range += 1
                continue
            values.append(value)
    if rejected_contact:
        warnings.append(f"{name} 的 {side} Polar 接触失败剔除 {rejected_contact} 拍")
    if rejected_range:
        warnings.append(f"{name} 的 {side} Polar 范围剔除 {rejected_range} 拍")
    if not values:
        raise ValueError(f"{name} 的 {side} 未读取到有效 Polar RR")
    return np.asarray(values, dtype=float), warnings


def _read_log_rri(
    path: Path, spec: HrvSource, *, side: str, name: str
) -> Tuple[np.ndarray, List[str]]:
    if not spec.regex:
        raise ValueError(f"{name} 的 {side} log 格式缺少 regex")
    pattern = re.compile(spec.regex)
    group_name = spec.rri_name or "rri"
    if group_name not in pattern.groupindex:
        raise ValueError(f"{name} 的 {side} regex 缺少命名捕获组 '{group_name}'")
    warnings: List[str] = []
    values: List[float] = []
    rejected_range = 0
    rejected_value = 0
    with path.open("r", encoding=spec.encoding, errors="replace") as handle:
        for raw in handle:
            for match in pattern.finditer(raw):
                text = match.group(group_name)
                try:
                    value = float(text)
                except (TypeError, ValueError):
                    rejected_value += 1
                    continue
                if value <= 0 or not np.isfinite(value):
                    rejected_value += 1
                    continue
                if not (spec.rr_min_ms <= value <= spec.rr_max_ms):
                    rejected_range += 1
                    continue
                values.append(value)
    if rejected_value:
        warnings.append(f"{name} 的 {side} 日志非数值或非正值 {rejected_value} 条")
    if rejected_range:
        warnings.append(f"{name} 的 {side} 日志范围剔除 {rejected_range} 拍")
    if not values:
        raise ValueError(f"{name} 的 {side} 日志未匹配到有效 RRI")
    return np.asarray(values, dtype=float), warnings


def _filter_range(
    values: np.ndarray, spec: HrvSource, warnings: List[str], label: str
) -> np.ndarray:
    mask = (values >= spec.rr_min_ms) & (values <= spec.rr_max_ms)
    rejected = int(len(values) - int(mask.sum()))
    if rejected:
        warnings.append(f"{label} 范围剔除 {rejected} 拍")
    return values[mask]


def _category(name: str) -> str:
    return name.split("_", 1)[0] if "_" in name else "数据"


def _relative_label(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def attach_prealigned_columns(records: Iterable[HrvPairInput], inputs: HrvInputs) -> None:
    """把预对齐列名写入每条记录，供 ``load_pair_sequences`` 使用。"""
    device_spec = HrvSource(rri_name=inputs.device_column)
    polar_spec = HrvSource(rri_name=inputs.polar_column)
    for record in records:
        if record.prealigned_path is not None:
            record.device = device_spec
            record.polar = polar_spec
            record.polar_base_column = inputs.polar_base_column if inputs.use_polar_base else None
