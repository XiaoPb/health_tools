"""PPI/HRV 分段对齐分析。

规则模型见 ``health_tools.models.rules``，输入声明、清洗、对齐、达标判定和
报告编写都在本子包内；文件读取复用 ``utils.csv_handler`` 与分析规则体系。
"""

from .alignment import group_metrics, rmssd, segment_align
from .models import HrvRecord, HrvSummary
from .pipeline import process_pair, run_hrv_analysis

__all__ = [
    "group_metrics",
    "rmssd",
    "segment_align",
    "HrvRecord",
    "HrvSummary",
    "process_pair",
    "run_hrv_analysis",
]
