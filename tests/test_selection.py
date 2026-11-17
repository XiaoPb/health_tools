"""测试数据选择/取值策略模块"""

import numpy as np
import pandas as pd
import pytest

from health_tools.utils.selection import (
    SelectionConfig,
    SelectionGate,
    SelectionStrategy,
    apply_selection,
)


@pytest.fixture
def sample_df():
    """创建测试数据"""
    return pd.DataFrame(
        {
            "time": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
            "value": [90, 92, 94, 95, 96, 96, 96, 96, 97, 97, 97, 97, 97, 96, 95, 94],
            "ref": [95, 95, 95, 95, 95, 95, 95, 95, 95, 95, 95, 95, 95, 95, 95, 95],
        }
    )


def test_first_after_strategy(sample_df):
    """测试 first_after 策略"""
    config = SelectionConfig(
        strategy=SelectionStrategy.FIRST_AFTER, parameters={"after_seconds": 5.0}, gates=[]
    )

    result = apply_selection(sample_df, config)

    assert "selected_value" in result.columns
    assert result["selected_value"].notna().sum() == 1
    assert result.loc[5, "selected_value"] == 96


def test_last_stable_strategy(sample_df):
    """测试 last_stable 策略"""
    config = SelectionConfig(
        strategy=SelectionStrategy.LAST_STABLE,
        parameters={"window": 3, "threshold": 1.0},
        gates=[],
    )

    result = apply_selection(sample_df, config)

    assert "selected_value" in result.columns
    # 最后稳定值应该在 10-12 附近
    selected_indices = result[result["selected_value"].notna()].index
    assert len(selected_indices) == 1
    assert selected_indices[0] >= 10


def test_stable_median_strategy(sample_df):
    """测试 stable_median 策略"""
    config = SelectionConfig(
        strategy=SelectionStrategy.STABLE_MEDIAN,
        parameters={"window": 3, "threshold": 0.5},
        gates=[],
    )

    result = apply_selection(sample_df, config)

    assert "selected_value" in result.columns
    # 稳定段的中位数应该接近 96-97
    selected_values = result["selected_value"].dropna()
    assert len(selected_values) > 0
    assert 95 <= selected_values.iloc[0] <= 98


def test_out_by_gate(sample_df):
    """测试 out_by 门限过滤"""
    gate = SelectionGate(type="out_by", threshold=3.0, mode="exclude")
    config = SelectionConfig(
        strategy=SelectionStrategy.FIRST_AFTER, parameters={"after_seconds": 0.0}, gates=[gate]
    )

    result = apply_selection(sample_df, config, ref_col="ref")

    # 误差超过 3 的样本被排除
    # value=90, ref=95 误差=5 应被排除
    # 过滤后应有选中值
    selected_indices = result[result["selected_value"].notna()].index
    assert len(selected_indices) > 0


def test_multiple_gates(sample_df):
    """测试多个门限组合"""
    gates = [
        SelectionGate(type="out_by", threshold=10.0, mode="exclude"),
        SelectionGate(type="stability", threshold=2.0, mode="exclude"),
    ]
    config = SelectionConfig(
        strategy=SelectionStrategy.FIRST_AFTER, parameters={"after_seconds": 0.0}, gates=gates
    )

    result = apply_selection(sample_df, config, ref_col="ref")

    # 应该有选中值（因为阈值较宽松）
    assert result["selected_value"].notna().any()


def test_segment_median_strategy(sample_df):
    """测试 segment_median 策略"""
    config = SelectionConfig(
        strategy=SelectionStrategy.SEGMENT_MEDIAN,
        parameters={"start_seconds": 5.0, "end_seconds": 10.0},
        gates=[],
    )

    result = apply_selection(sample_df, config)

    assert "selected_value" in result.columns
    # 5-10秒段的中位数
    segment = sample_df[(sample_df["time"] >= 5) & (sample_df["time"] <= 10)]
    expected_median = segment["value"].median()
    selected_value = result["selected_value"].dropna().iloc[0]
    # 放宽精度要求
    assert abs(selected_value - expected_median) < 1.0


def test_empty_result_after_filtering():
    """测试过滤后无数据的情况"""
    df = pd.DataFrame({"time": [1, 2, 3], "value": [10, 20, 30], "ref": [100, 100, 100]})

    gate = SelectionGate(type="out_by", threshold=5.0, mode="exclude")
    config = SelectionConfig(
        strategy=SelectionStrategy.FIRST_AFTER, parameters={"after_seconds": 0.0}, gates=[gate]
    )

    result = apply_selection(df, config, ref_col="ref")

    # 所有样本误差都超过阈值，应该没有选中值
    assert result["selected_value"].isna().all()


def test_invalid_strategy_raises_error(sample_df):
    """测试无效策略"""
    config = SelectionConfig(strategy="invalid_strategy", parameters={}, gates=[])  # type: ignore

    with pytest.raises(ValueError, match="Unknown strategy"):
        apply_selection(sample_df, config)


def test_missing_ref_column_with_out_by_gate(sample_df):
    """测试 out_by 门限缺少 ref 列"""
    gate = SelectionGate(type="out_by", threshold=5.0, mode="exclude")
    config = SelectionConfig(
        strategy=SelectionStrategy.FIRST_AFTER, parameters={"after_seconds": 0.0}, gates=[gate]
    )

    df_no_ref = sample_df.drop(columns=["ref"])

    with pytest.raises(ValueError, match="out_by gate requires ref_col"):
        apply_selection(df_no_ref, config)
