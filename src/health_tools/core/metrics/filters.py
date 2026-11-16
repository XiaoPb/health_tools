"""增强统计引擎 - 过滤器"""

from typing import Callable

import pandas as pd


FilterFunc = Callable[[pd.DataFrame], pd.Series]


def create_out_by_filter(threshold: float, ref_col: str = "ref") -> FilterFunc:
    """创建误差过滤器

    Args:
        threshold: 误差阈值
        ref_col: 参考值列名

    Returns:
        过滤函数
    """

    def filter_func(df: pd.DataFrame) -> pd.Series:
        error = abs(df["value"] - df[ref_col])
        return error <= threshold

    return filter_func


def create_snr_filter(threshold: float) -> FilterFunc:
    """创建 SNR 过滤器

    Args:
        threshold: SNR 阈值

    Returns:
        过滤函数
    """

    def filter_func(df: pd.DataFrame) -> pd.Series:
        return df["snr"] >= threshold

    return filter_func


def create_percentile_filter(lower: float = 0, upper: float = 100) -> FilterFunc:
    """创建百分位过滤器

    Args:
        lower: 下百分位
        upper: 上百分位

    Returns:
        过滤函数
    """

    def filter_func(df: pd.DataFrame) -> pd.Series:
        lower_val = df["value"].quantile(lower / 100)
        upper_val = df["value"].quantile(upper / 100)
        return (df["value"] >= lower_val) & (df["value"] <= upper_val)

    return filter_func
