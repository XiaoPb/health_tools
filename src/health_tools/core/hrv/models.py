"""HRV 分析规则的强类型模型与达标判定。"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Mapping, Optional, Tuple

from health_tools.models.rules import AnalysisRule

HRV_SOURCE_FORMATS = {"csv", "chip", "polar_txt", "log"}
HRV_METRICS = {
    "mae",
    "abs_rmssd_diff",
    "rmssd_device",
    "rmssd_polar",
    "mae_before",
    "abs_rmssd_diff_before",
    "artifact_ratio",
    "n",
}
HRV_OPERATORS = {"<", "<=", ">", ">=", "==", "!="}

_METRIC_LABELS = {
    "mae": "MAE",
    "abs_rmssd_diff": "|RMSSD差|",
    "rmssd_device": "RMSSD_dev",
    "rmssd_polar": "RMSSD_pol",
    "mae_before": "MAE剔前",
    "abs_rmssd_diff_before": "|dR|剔前",
    "artifact_ratio": "剔除占比",
    "n": "对齐拍数",
}


def _as_mapping(value: Any, path: str) -> Dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"{path} 必须是映射")
    return {str(key): item for key, item in value.items()}


def _as_str(value: Any, path: str, *, default: Optional[str] = None) -> Optional[str]:
    if value is None:
        return default
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path} 必须是非空字符串")
    return value.strip()


def _as_bool(value: Any, path: str, *, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"{path} 必须是布尔值")
    return value


def _as_number(
    value: Any,
    path: str,
    *,
    default: Optional[float] = None,
    minimum: Optional[float] = None,
    exclusive_minimum: bool = False,
) -> float:
    if value is None:
        if default is None:
            raise ValueError(f"{path} 不能为空")
        return float(default)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{path} 必须是数值")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{path} 必须是有限数")
    if minimum is not None:
        if exclusive_minimum and number <= minimum:
            raise ValueError(f"{path} 必须大于 {minimum}")
        if not exclusive_minimum and number < minimum:
            raise ValueError(f"{path} 不能小于 {minimum}")
    return number


def _as_int(
    value: Any,
    path: str,
    *,
    default: Optional[int] = None,
    minimum: int = 0,
) -> int:
    number = _as_number(value, path, default=default, minimum=minimum)
    if not number.is_integer():
        raise ValueError(f"{path} 必须是整数")
    return int(number)


@dataclass(frozen=True)
class HrvSource:
    """设备或 Polar 单侧输入声明。"""

    format: str = "csv"
    path: Optional[str] = None
    glob: Optional[str] = None
    delimiter: str = ","
    encoding: str = "utf-8-sig"
    rri_name: str = "rri"
    rri_columns: Tuple[str, ...] = ()
    valid_column: str = "rri_valid_num"
    frame_column: str = "frame_cnt"
    sample_rate: Optional[float] = None
    phase: Optional[int] = None
    chip: Optional[str] = None
    regex: Optional[str] = None
    rr_min_ms: float = 300.0
    rr_max_ms: float = 2000.0
    contact_filter: bool = True
    header_row: Optional[int] = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], path: str) -> "HrvSource":
        source_format = _as_str(data.get("format"), f"{path}.format", default="csv") or "csv"
        if source_format not in HRV_SOURCE_FORMATS:
            raise ValueError(f"{path}.format 仅支持: " + ", ".join(sorted(HRV_SOURCE_FORMATS)))
        rri_columns_raw = data.get("rri_columns")
        if rri_columns_raw is None:
            rri_columns: Tuple[str, ...] = ()
        elif isinstance(rri_columns_raw, (list, tuple)) and rri_columns_raw:
            rri_columns = tuple(
                _as_str(item, f"{path}.rri_columns[{index}]") or ""
                for index, item in enumerate(rri_columns_raw)
            )
        else:
            raise ValueError(f"{path}.rri_columns 必须是非空列表")
        regex = _as_str(data.get("regex"), f"{path}.regex")
        rri_name = _as_str(data.get("rri_name"), f"{path}.rri_name", default="rri") or "rri"
        if source_format == "log":
            if not regex:
                raise ValueError(f"{path}.regex 是 log 格式的必填项")
            try:
                compiled = re.compile(regex)
            except re.error as exc:
                raise ValueError(f"{path}.regex 正则错误: {exc}") from exc
            if rri_name not in compiled.groupindex:
                raise ValueError(f"{path}.regex 缺少命名捕获组 '{rri_name}'")
        phase_value = data.get("phase")
        phase = None if phase_value is None else _as_int(phase_value, f"{path}.phase", minimum=0)
        return cls(
            format=source_format,
            path=_as_str(data.get("path"), f"{path}.path"),
            glob=_as_str(data.get("glob"), f"{path}.glob"),
            delimiter=_as_str(data.get("delimiter"), f"{path}.delimiter", default=",") or ",",
            encoding=_as_str(data.get("encoding"), f"{path}.encoding", default="utf-8-sig")
            or "utf-8-sig",
            rri_name=rri_name,
            rri_columns=rri_columns,
            valid_column=_as_str(
                data.get("valid_column"), f"{path}.valid_column", default="rri_valid_num"
            )
            or "rri_valid_num",
            frame_column=_as_str(
                data.get("frame_column"), f"{path}.frame_column", default="frame_cnt"
            )
            or "frame_cnt",
            sample_rate=(
                None
                if data.get("sample_rate") is None
                else _as_number(
                    data.get("sample_rate"),
                    f"{path}.sample_rate",
                    minimum=0,
                    exclusive_minimum=True,
                )
            ),
            phase=phase,
            chip=_as_str(data.get("chip"), f"{path}.chip"),
            regex=regex,
            rr_min_ms=_as_number(
                data.get("rr_min_ms"),
                f"{path}.rr_min_ms",
                default=300.0,
                minimum=0,
                exclusive_minimum=True,
            ),
            rr_max_ms=_as_number(
                data.get("rr_max_ms"),
                f"{path}.rr_max_ms",
                default=2000.0,
                minimum=0,
                exclusive_minimum=True,
            ),
            contact_filter=_as_bool(
                data.get("contact_filter"), f"{path}.contact_filter", default=True
            ),
            header_row=(
                None
                if data.get("header_row") is None
                else _as_int(data.get("header_row"), f"{path}.header_row", minimum=1)
            ),
        )

    @property
    def display_path(self) -> str:
        return self.path or self.glob or ""


@dataclass(frozen=True)
class HrvPair:
    name: str
    device: HrvSource
    polar: HrvSource

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], path: str) -> "HrvPair":
        name = _as_str(data.get("name"), f"{path}.name")
        if name is None:
            raise ValueError(f"{path}.name 不能为空")
        device = HrvSource.from_dict(
            _as_mapping(data.get("device"), f"{path}.device"), f"{path}.device"
        )
        polar = HrvSource.from_dict(
            _as_mapping(data.get("polar"), f"{path}.polar"), f"{path}.polar"
        )
        for side, source in (("device", device), ("polar", polar)):
            if not source.path and not source.glob:
                raise ValueError(f"{path}.{side} 必须提供 path 或 glob")
        return cls(name=name, device=device, polar=polar)


@dataclass(frozen=True)
class HrvInputs:
    mode: str = "prealigned"
    glob: str = "**/*_prealigned.csv"
    name_suffix: str = "_prealigned"
    device_column: str = "device"
    polar_column: str = "polar_raw"
    polar_base_column: str = "polar_base"
    use_polar_base: bool = False
    pairs: Tuple[HrvPair, ...] = ()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HrvInputs":
        mode = _as_str(data.get("mode"), "inputs.mode", default="prealigned") or "prealigned"
        if mode not in {"prealigned", "separate"}:
            raise ValueError("inputs.mode 必须是 prealigned 或 separate")
        pairs: Tuple[HrvPair, ...] = ()
        if mode == "separate":
            raw_pairs = data.get("pairs")
            if not isinstance(raw_pairs, (list, tuple)) or not raw_pairs:
                raise ValueError("inputs.pairs 必须是非空列表")
            parsed: List[HrvPair] = []
            seen = set()
            for index, item in enumerate(raw_pairs):
                pair = HrvPair.from_dict(
                    _as_mapping(item, f"inputs.pairs[{index}]"), f"inputs.pairs[{index}]"
                )
                if pair.name in seen:
                    raise ValueError(f"inputs.pairs[{index}].name 重复: {pair.name}")
                seen.add(pair.name)
                parsed.append(pair)
            pairs = tuple(parsed)
        return cls(
            mode=mode,
            glob=_as_str(data.get("glob"), "inputs.glob", default="**/*_prealigned.csv")
            or "**/*_prealigned.csv",
            name_suffix=_as_str(
                data.get("name_suffix"), "inputs.name_suffix", default="_prealigned"
            )
            or "",
            device_column=_as_str(
                data.get("device_column"), "inputs.device_column", default="device"
            )
            or "device",
            polar_column=_as_str(
                data.get("polar_column"), "inputs.polar_column", default="polar_raw"
            )
            or "polar_raw",
            polar_base_column=_as_str(
                data.get("polar_base_column"), "inputs.polar_base_column", default="polar_base"
            )
            or "polar_base",
            use_polar_base=_as_bool(
                data.get("use_polar_base"), "inputs.use_polar_base", default=False
            ),
            pairs=pairs,
        )


@dataclass(frozen=True)
class HrvCriterion:
    metric: str
    op: str
    threshold: float
    pass_ratio: float = 1.0
    label: str = ""

    def __post_init__(self) -> None:
        if self.metric not in HRV_METRICS:
            raise ValueError(f"criteria.metric 仅支持: {', '.join(sorted(HRV_METRICS))}")
        if self.op not in HRV_OPERATORS:
            raise ValueError(f"criteria.op 仅支持: {', '.join(sorted(HRV_OPERATORS))}")
        if not math.isfinite(self.threshold):
            raise ValueError("criteria.threshold 必须是有限数")
        ratio = float(self.pass_ratio)
        if ratio > 1.0:
            ratio /= 100.0
        if not math.isfinite(ratio) or ratio < 0 or ratio > 1:
            raise ValueError("criteria.pass_ratio 必须是 0~1 或 0~100 的数值")
        object.__setattr__(self, "pass_ratio", ratio)
        if not self.label:
            object.__setattr__(self, "label", self._default_label())

    def _default_label(self) -> str:
        metric = _METRIC_LABELS.get(self.metric, self.metric)
        symbols = {"<": "<", "<=": "≤", ">": ">", ">=": "≥", "==": "=", "!=": "≠"}
        unit = "ms" if self.metric in {"mae", "abs_rmssd_diff"} else ""
        return f"{metric}{symbols.get(self.op, self.op)}{self._format_threshold()}{unit}"

    def _format_threshold(self) -> str:
        if float(self.threshold).is_integer():
            return str(int(self.threshold))
        return f"{self.threshold:g}"

    @property
    def pass_percent(self) -> float:
        return self.pass_ratio * 100.0

    def passed(self, record: "HrvRecord") -> bool:
        value = record.metric(self.metric)
        if value is None:
            return False
        threshold = float(self.threshold)
        epsilon = 1e-9
        if self.op == "<":
            return value < threshold - epsilon
        if self.op == "<=":
            return value <= threshold + epsilon
        if self.op == ">":
            return value > threshold + epsilon
        if self.op == ">=":
            return value >= threshold - epsilon
        if self.op == "==":
            return abs(value - threshold) <= epsilon
        return abs(value - threshold) > epsilon

    def overall_passed(self, passed_count: int, total: int) -> bool:
        if total <= 0:
            return False
        return passed_count / total >= self.pass_ratio - 1e-9


@dataclass(frozen=True)
class HrvAlignmentConfig:
    segment_beats: int = 50
    continuity_penalty: float = 4.0
    clean: bool = True
    trim: bool = True
    mae_bad_ms: float = 22.0
    lag_range: int = 150

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HrvAlignmentConfig":
        return cls(
            segment_beats=_as_int(
                data.get("segment_beats"), "alignment.segment_beats", default=50, minimum=1
            ),
            continuity_penalty=_as_number(
                data.get("continuity_penalty"),
                "alignment.continuity_penalty",
                default=4.0,
                minimum=0,
            ),
            clean=_as_bool(data.get("clean"), "alignment.clean", default=True),
            trim=_as_bool(data.get("trim"), "alignment.trim", default=True),
            mae_bad_ms=_as_number(
                data.get("mae_bad_ms"), "alignment.mae_bad_ms", default=22.0, minimum=0
            ),
            lag_range=_as_int(data.get("lag_range"), "alignment.lag_range", default=150, minimum=1),
        )


@dataclass(frozen=True)
class HrvArtifactConfig:
    enabled: bool = True
    residual_ms: float = 40.0
    use_residual: bool = True
    use_missed: bool = True
    use_extra: bool = True
    use_ectopic: bool = True

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HrvArtifactConfig":
        return cls(
            enabled=_as_bool(data.get("enabled"), "artifacts.enabled", default=True),
            residual_ms=_as_number(
                data.get("residual_ms"), "artifacts.residual_ms", default=40.0, minimum=0
            ),
            use_residual=_as_bool(data.get("use_residual"), "artifacts.use_residual", default=True),
            use_missed=_as_bool(data.get("use_missed"), "artifacts.use_missed", default=True),
            use_extra=_as_bool(data.get("use_extra"), "artifacts.use_extra", default=True),
            use_ectopic=_as_bool(data.get("use_ectopic"), "artifacts.use_ectopic", default=True),
        )


@dataclass(frozen=True)
class HrvReportConfig:
    xlsx: bool = True
    ppt: bool = True
    charts: bool = True
    ppt_template: Optional[str] = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HrvReportConfig":
        return cls(
            xlsx=_as_bool(data.get("xlsx"), "reports.xlsx", default=True),
            ppt=_as_bool(data.get("ppt"), "reports.ppt", default=True),
            charts=_as_bool(data.get("charts"), "reports.charts", default=True),
            ppt_template=_as_str(data.get("ppt_template"), "reports.ppt_template"),
        )


@dataclass(frozen=True)
class HrvRule:
    inputs: HrvInputs = field(default_factory=HrvInputs)
    criteria: Tuple[HrvCriterion, ...] = ()
    alignment: HrvAlignmentConfig = field(default_factory=HrvAlignmentConfig)
    artifacts: HrvArtifactConfig = field(default_factory=HrvArtifactConfig)
    reports: HrvReportConfig = field(default_factory=HrvReportConfig)
    description: str = ""
    rule_file: str = ""

    @classmethod
    def from_analysis_rule(
        cls,
        rule: AnalysisRule,
        *,
        chip_name: Optional[str] = None,
        sample_rate: Optional[float] = None,
        rule_file: str = "",
    ) -> "HrvRule":
        if rule.type != "hrv":
            raise ValueError("规则 type 不是 hrv")
        if not isinstance(rule.inputs, Mapping) or not rule.inputs:
            raise ValueError("HRV 规则缺少有效的 inputs 输入声明")
        for field_name, value in (
            ("alignment", rule.alignment),
            ("artifacts", rule.artifacts),
            ("reports", rule.reports),
        ):
            if not isinstance(value, Mapping):
                raise ValueError(f"HRV 规则 '{field_name}' 必须是映射")
        inputs = HrvInputs.from_dict(rule.inputs)
        criteria: List[HrvCriterion] = []
        labels = set()
        for index, item in enumerate(rule.criteria or []):
            if not isinstance(item, Mapping):
                raise ValueError(f"criteria[{index}] 必须是映射")
            criterion = HrvCriterion(
                metric=str(item.get("metric", "")),
                op=str(item.get("op", "")),
                threshold=_as_number(item.get("threshold"), f"criteria[{index}].threshold"),
                pass_ratio=_as_number(
                    item.get("pass_ratio"), f"criteria[{index}].pass_ratio", default=1.0
                ),
                label=str(item.get("label") or ""),
            )
            label = criterion.label
            if label in labels:
                suffix = 2
                while f"{label}#{suffix}" in labels:
                    suffix += 1
                criterion = replace(criterion, label=f"{label}#{suffix}")
                label = criterion.label
            labels.add(label)
            criteria.append(criterion)
        if not criteria:
            raise ValueError("HRV 规则 'criteria' 必须是非空列表")
        pairs = _apply_overrides(inputs, chip_name=chip_name, sample_rate=sample_rate)
        return cls(
            inputs=pairs,
            criteria=tuple(criteria),
            alignment=HrvAlignmentConfig.from_dict(rule.alignment),
            artifacts=HrvArtifactConfig.from_dict(rule.artifacts),
            reports=HrvReportConfig.from_dict(rule.reports),
            description=rule.description,
            rule_file=rule_file,
        )


def _apply_overrides(
    inputs: HrvInputs,
    *,
    chip_name: Optional[str],
    sample_rate: Optional[float],
) -> HrvInputs:
    if not inputs.pairs:
        return inputs
    pairs: List[HrvPair] = []
    for pair in inputs.pairs:
        pairs.append(
            HrvPair(
                name=pair.name,
                device=_override_source(pair.device, chip_name, sample_rate),
                polar=_override_source(pair.polar, chip_name, sample_rate),
            )
        )
    return replace(inputs, pairs=tuple(pairs))


def _override_source(
    source: HrvSource, chip_name: Optional[str], sample_rate: Optional[float]
) -> HrvSource:
    chip = source.chip or chip_name
    rate = source.sample_rate
    if rate is None and sample_rate is not None:
        rate = float(sample_rate)
    return replace(source, chip=chip, sample_rate=rate)


@dataclass
class HrvRecord:
    """一条 Device/Polar 配对记录的对齐与达标结果。"""

    name: str
    category: str
    device_source: str
    polar_source: str
    n: int
    n_art: int
    mae0: float
    mae1: float
    rmd0: float
    rmp0: float
    rmd1: float
    rmp1: float
    dR0: float
    dR1: float
    trimmed: int = 0
    n_segments: int = 0
    figure: Optional[str] = None
    marked_figure: Optional[str] = None
    alignment_figure: Optional[str] = None
    criterion_pass: Dict[str, bool] = field(default_factory=dict)
    overall_pass: bool = False
    error: str = ""
    warnings: List[str] = field(default_factory=list)
    align: Any = field(default=None, repr=False)
    aligned_device: Any = field(default=None, repr=False)
    aligned_polar: Any = field(default=None, repr=False)
    final_device: Any = field(default=None, repr=False)
    final_polar: Any = field(default=None, repr=False)
    mask: Any = field(default=None, repr=False)
    kinds: List[str] = field(default_factory=list, repr=False)

    @property
    def conclusion(self) -> str:
        return "达标" if self.overall_pass else "未达标"

    @property
    def passed_count(self) -> int:
        return sum(1 for value in self.criterion_pass.values() if value)

    def metric(self, name: str) -> Optional[float]:
        values = {
            "mae": self.mae1,
            "abs_rmssd_diff": self.dR1,
            "rmssd_device": self.rmd1,
            "rmssd_polar": self.rmp1,
            "mae_before": self.mae0,
            "abs_rmssd_diff_before": self.dR0,
            "artifact_ratio": (self.n_art / self.n) if self.n else None,
            "n": float(self.n),
        }
        value = values.get(name)
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "device_source": self.device_source,
            "polar_source": self.polar_source,
            "n": self.n,
            "n_art": self.n_art,
            "mae0": self.mae0,
            "mae1": self.mae1,
            "rmd0": self.rmd0,
            "rmp0": self.rmp0,
            "rmd1": self.rmd1,
            "rmp1": self.rmp1,
            "dR0": self.dR0,
            "dR1": self.dR1,
            "trimmed": self.trimmed,
            "n_segments": self.n_segments,
            "criterion_pass": dict(self.criterion_pass),
            "overall_pass": self.overall_pass,
            "figure": self.figure,
            "marked_figure": self.marked_figure,
            "alignment_figure": self.alignment_figure,
            "error": self.error,
            "warnings": list(self.warnings),
        }


@dataclass
class HrvSummary:
    records: List[HrvRecord]
    criteria: List[HrvCriterion]
    skipped: List[Dict[str, str]] = field(default_factory=list)
    source: str = ""
    description: str = ""

    @property
    def total(self) -> int:
        return len(self.records)

    def criterion_passed_count(self, criterion: HrvCriterion) -> int:
        return sum(
            1
            for record in self.records
            if record.criterion_pass.get(criterion.label, criterion.passed(record))
        )

    def criterion_overall_passed(self, criterion: HrvCriterion) -> bool:
        return criterion.overall_passed(self.criterion_passed_count(criterion), self.total)

    @property
    def overall_pass(self) -> bool:
        return bool(self.records) and all(
            self.criterion_overall_passed(criterion) for criterion in self.criteria
        )

    def criterion_rows(self) -> List[Dict[str, Any]]:
        rows = []
        for criterion in self.criteria:
            count = self.criterion_passed_count(criterion)
            rows.append(
                {
                    "label": criterion.label,
                    "metric": criterion.metric,
                    "op": criterion.op,
                    "threshold": criterion.threshold,
                    "pass_ratio": criterion.pass_ratio,
                    "passed": count,
                    "total": self.total,
                    "ratio": (count / self.total) if self.total else 0.0,
                    "overall_pass": criterion.overall_passed(count, self.total),
                }
            )
        return rows

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "description": self.description,
            "criteria": [
                {
                    "label": criterion.label,
                    "metric": criterion.metric,
                    "op": criterion.op,
                    "threshold": criterion.threshold,
                    "pass_ratio": criterion.pass_ratio,
                }
                for criterion in self.criteria
            ],
            "overall_pass": self.overall_pass,
            "criterion_status": self.criterion_rows(),
            "records": [record.to_dict() for record in self.records],
            "skipped": list(self.skipped),
        }


def format_ratio(value: float) -> str:
    return f"{value * 100:.0f}%"


def format_number(value: Optional[float], digits: int = 2) -> str:
    if value is None:
        return "-"
    if not math.isfinite(float(value)):
        return "-"
    return f"{float(value):.{digits}f}"
