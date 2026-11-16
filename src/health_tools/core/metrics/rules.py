"""增强统计引擎 - 内置指标"""

import pandas as pd

from .registry import get_registry


def mae(df: pd.DataFrame) -> float:
    """平均绝对误差"""
    return abs(df["value"] - df["ref"]).mean()


def rmse(df: pd.DataFrame) -> float:
    """均方根误差"""
    return ((df["value"] - df["ref"]) ** 2).mean() ** 0.5


def within_threshold(df: pd.DataFrame, threshold: float = 3.0) -> float:
    """阈值内准确度"""
    error = abs(df["value"] - df["ref"])
    return (error <= threshold).mean()


def median_error(df: pd.DataFrame) -> float:
    """中位数误差"""
    return abs(df["value"] - df["ref"]).median()


def p95_error(df: pd.DataFrame) -> float:
    """95分位误差"""
    return abs(df["value"] - df["ref"]).quantile(0.95)


def bias(df: pd.DataFrame) -> float:
    """偏差（平均误差）"""
    return (df["value"] - df["ref"]).mean()


def register_builtin_metrics():
    """注册内置指标"""
    registry = get_registry()

    registry.register_metric("mae", mae)
    registry.register_metric("rmse", rmse)
    registry.register_metric("within_3", lambda df: within_threshold(df, 3.0))
    registry.register_metric("within_5", lambda df: within_threshold(df, 5.0))
    registry.register_metric("median_error", median_error)
    registry.register_metric("p95_error", p95_error)
    registry.register_metric("bias", bias)

    # 注册预设组合
    registry.register_profile("basic", ["mae", "rmse", "within_3"])
    registry.register_profile(
        "accuracy", ["mae", "rmse", "within_3", "within_5", "median_error"]
    )
    registry.register_profile("full", list(registry.list_metrics()))


# 自动注册
register_builtin_metrics()
