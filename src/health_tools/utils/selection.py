"""数据选择/取值策略模块

提供多种数据选择策略，用于从时序数据中提取代表性取值。
"""

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, List, Optional

import pandas as pd


class SelectionStrategy(str, Enum):
    """数据选择策略"""

    FIRST_AFTER = "first_after"  # 首个稳定后取值
    LAST_STABLE = "last_stable"  # 最后稳定值
    STABLE_MEDIAN = "stable_median"  # 稳定段中位数
    STABLE_MEAN = "stable_mean"  # 稳定段均值
    SEGMENT_MEDIAN = "segment_median"  # 指定时间段中位数


@dataclass
class SelectionGate:
    """选择门限条件"""

    type: str  # "deadline", "error_gt", "out_by"（兼容旧误差门限）, "stability", "snr"
    threshold: float
    mode: str = "exclude"  # "exclude" or "require"


@dataclass
class SelectionConfig:
    """选择配置"""

    strategy: SelectionStrategy
    parameters: Dict[str, Any]
    gates: List[SelectionGate]


def apply_selection(
    df: pd.DataFrame,
    config: SelectionConfig,
    value_col: str = "value",
    time_col: str = "time",
    ref_col: Optional[str] = None,
) -> pd.DataFrame:
    """应用选择策略

    Args:
        df: 输入数据
        config: 选择配置
        value_col: 取值列名
        time_col: 时间列名
        ref_col: 参考值列名（用于计算误差）

    Returns:
        包含 selected_value 列的 DataFrame
    """
    if "test_id" in df:
        keys = [name for name in ("version", "test_id") if name in df]
        result = df.reset_index(drop=True)
        result["selected_value"] = float("nan")
        for _, group in result.groupby(keys, dropna=False, sort=False):
            selected = apply_selection(
                group.drop(columns="test_id"), config, value_col, time_col, ref_col
            )
            result.loc[group.index, "selected_value"] = selected["selected_value"]
        result.index = df.index
        return result
    result = df.copy()

    # 应用门限过滤
    mask = pd.Series(True, index=result.index)
    for gate in config.gates:
        gate_mask = _apply_gate(result, gate, value_col, ref_col, time_col)
        if gate.mode == "exclude":
            mask &= ~gate_mask
        else:
            mask &= gate_mask

    filtered = result[mask].copy()

    # 应用选择策略
    if config.strategy == SelectionStrategy.FIRST_AFTER:
        after_seconds = config.parameters.get("after_seconds", 0.0)
        selected = filtered[filtered[time_col] >= after_seconds].iloc[:1]

    elif config.strategy == SelectionStrategy.LAST_STABLE:
        window = config.parameters.get("window", 10)
        threshold = config.parameters.get("threshold", 1.0)
        selected = _find_last_stable(filtered, value_col, window, threshold)

    elif config.strategy == SelectionStrategy.STABLE_MEDIAN:
        window = config.parameters.get("window", 10)
        threshold = config.parameters.get("threshold", 1.0)
        stable = _find_stable_segments(filtered, value_col, window, threshold)
        selected = stable.iloc[:1].copy()
        selected[value_col] = stable[value_col].median()

    elif config.strategy == SelectionStrategy.STABLE_MEAN:
        window = config.parameters.get("window", 10)
        threshold = config.parameters.get("threshold", 1.0)
        stable = _find_stable_segments(filtered, value_col, window, threshold)
        selected = stable.iloc[:1].copy()
        selected[value_col] = stable[value_col].mean()

    elif config.strategy == SelectionStrategy.SEGMENT_MEDIAN:
        start = config.parameters.get("start_seconds", 0.0)
        end = config.parameters.get("end_seconds", float("inf"))
        segment = filtered[(filtered[time_col] >= start) & (filtered[time_col] <= end)]
        selected = segment.iloc[:1].copy()
        selected[value_col] = segment[value_col].median()

    else:
        raise ValueError(f"Unknown strategy: {config.strategy}")

    result.loc[selected.index, "selected_value"] = selected[value_col]
    return result


def _apply_gate(
    df: pd.DataFrame,
    gate: SelectionGate,
    value_col: str,
    ref_col: Optional[str],
    time_col: str = "time",
) -> pd.Series:
    """应用门限条件"""
    if gate.type == "deadline":
        valid = df[value_col].gt(0) & df[value_col].lt(float("inf"))
        return pd.Series(not (valid & df[time_col].le(gate.threshold)).any(), index=df.index)
    if gate.type in ("error_gt", "out_by"):
        if ref_col is None:
            raise ValueError(f"{gate.type} gate requires ref_col")
        error = abs(df[value_col] - df[ref_col])
        return error > gate.threshold

    elif gate.type == "stability":
        rolling = df[value_col].rolling(window=3, center=True)
        std = rolling.std()
        return std > gate.threshold

    elif gate.type == "snr":
        if "snr" not in df.columns:
            raise ValueError("snr gate requires snr column")
        return df["snr"] < gate.threshold

    else:
        raise ValueError(f"Unknown gate type: {gate.type}")


def _find_last_stable(
    df: pd.DataFrame, value_col: str, window: int, threshold: float
) -> pd.DataFrame:
    """找到最后的稳定值"""
    rolling = df[value_col].rolling(window=window, center=False)
    std = rolling.std()
    stable = df[std <= threshold]
    return stable.iloc[-1:] if len(stable) > 0 else df.iloc[:0]


def _find_stable_segments(
    df: pd.DataFrame, value_col: str, window: int, threshold: float
) -> pd.DataFrame:
    """找到稳定段"""
    rolling = df[value_col].rolling(window=window, center=True)
    std = rolling.std()
    return df[std <= threshold]
