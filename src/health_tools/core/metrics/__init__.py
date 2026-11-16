"""增强统计引擎"""

from .engine import compute_metrics, compute_profile
from .filters import (
    FilterFunc,
    create_out_by_filter,
    create_percentile_filter,
    create_snr_filter,
)
from .registry import MetricRegistry, get_registry
from .report_xlsx import save_metrics_xlsx
from .rules import register_builtin_metrics

__all__ = [
    "compute_metrics",
    "compute_profile",
    "FilterFunc",
    "create_out_by_filter",
    "create_snr_filter",
    "create_percentile_filter",
    "MetricRegistry",
    "get_registry",
    "save_metrics_xlsx",
    "register_builtin_metrics",
]
