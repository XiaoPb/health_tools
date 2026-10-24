"""PPI/HRV 分段对齐分析。

该子包把 ``health_tools_segmented_alignment_final/scripts`` 中的 RRI 导入、
伪影清洗、DP 分段对齐、不一致拍剔除、达标判定和 xlsx/PPT 报告迁移为可复用模块。
"""

from .alignment import group_metrics, rmssd, segment_align
from .models import (
    HrvAlignmentConfig,
    HrvArtifactConfig,
    HrvCriterion,
    HrvInputs,
    HrvPair,
    HrvRecord,
    HrvReportConfig,
    HrvRule,
    HrvSource,
    HrvSummary,
)
from .pipeline import process_pair, run_hrv_analysis

__all__ = [
    "group_metrics",
    "rmssd",
    "segment_align",
    "HrvAlignmentConfig",
    "HrvArtifactConfig",
    "HrvCriterion",
    "HrvInputs",
    "HrvPair",
    "HrvRecord",
    "HrvReportConfig",
    "HrvRule",
    "HrvSource",
    "HrvSummary",
    "process_pair",
    "run_hrv_analysis",
]
