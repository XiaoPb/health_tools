"""增强统计引擎 - 核心"""

from typing import Any, Dict, List, Optional

import pandas as pd

from .filters import FilterFunc
from .registry import get_registry


def compute_metrics(
    df: pd.DataFrame,
    metrics: List[str],
    filters: Optional[List[FilterFunc]] = None,
    group_by: Optional[str] = None,
) -> Dict[str, Any]:
    """计算指标

    Args:
        df: 输入数据
        metrics: 指标列表
        filters: 过滤函数列表
        group_by: 分组列名

    Returns:
        指标结果字典
    """
    registry = get_registry()

    # 应用过滤
    if filters:
        mask = pd.Series(True, index=df.index)
        for filter_func in filters:
            mask &= filter_func(df)
        df = df[mask]

    # 计算指标
    if group_by:
        results = {}
        for group_name, group_df in df.groupby(group_by):
            group_results = {}
            for metric_name in metrics:
                metric_func = registry.get_metric(metric_name)
                group_results[metric_name] = metric_func(group_df)
            results[group_name] = group_results
        return results
    else:
        results = {}
        for metric_name in metrics:
            metric_func = registry.get_metric(metric_name)
            results[metric_name] = metric_func(df)
        return results


def compute_profile(
    df: pd.DataFrame,
    profile_name: str,
    filters: Optional[List[FilterFunc]] = None,
    group_by: Optional[str] = None,
) -> Dict[str, Any]:
    """使用预设组合计算指标

    Args:
        df: 输入数据
        profile_name: 组合名称
        filters: 过滤函数列表
        group_by: 分组列名

    Returns:
        指标结果字典
    """
    registry = get_registry()
    metrics = registry.get_profile(profile_name)
    return compute_metrics(df, metrics, filters, group_by)
