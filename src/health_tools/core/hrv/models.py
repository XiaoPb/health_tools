"""HRV 结果模型。

规则模型统一放在 ``health_tools.models.rules``，本模块只保存分析结果。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from health_tools.models.rules import HrvCriterionRule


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

    events: List[dict] = field(default_factory=list, repr=False)
    trace: Dict[str, Any] = field(default_factory=dict)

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
            "trace": self.trace,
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
    criteria: List[HrvCriterionRule]
    skipped: List[Dict[str, str]] = field(default_factory=list)
    source: str = ""
    description: str = ""

    @property
    def total(self) -> int:
        return len(self.records)

    def criterion_passed_count(self, criterion: HrvCriterionRule) -> int:
        return sum(
            1
            for record in self.records
            if record.criterion_pass.get(
                criterion.label, criterion.matches(record.metric(criterion.metric))
            )
        )

    def criterion_overall_passed(self, criterion: HrvCriterionRule) -> bool:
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
