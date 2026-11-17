"""测试增强统计引擎"""

import pandas as pd
import pytest

from health_tools.core.metrics import (
    compute_metrics,
    compute_profile,
    create_out_by_filter,
    create_snr_filter,
    get_registry,
)


@pytest.fixture
def sample_data():
    """创建测试数据"""
    return pd.DataFrame(
        {
            "version": ["v1"] * 10 + ["v2"] * 10,
            "value": [95, 96, 94, 97, 93, 96, 95, 94, 96, 97, 90, 91, 89, 92, 88, 91, 90, 89, 91, 92],
            "ref": [95] * 10 + [90] * 10,
            "snr": [0.8, 0.9, 0.7, 0.85, 0.6, 0.88, 0.82, 0.75, 0.87, 0.9, 0.5, 0.6, 0.4, 0.65, 0.3, 0.58, 0.52, 0.45, 0.62, 0.68],
        }
    )


def test_compute_basic_metrics(sample_data):
    """测试基础指标计算"""
    metrics = ["mae", "rmse"]
    results = compute_metrics(sample_data, metrics)

    assert "mae" in results
    assert "rmse" in results
    assert results["mae"] > 0
    assert results["rmse"] > 0


def test_compute_accuracy_metrics(sample_data):
    """测试准确度指标"""
    metrics = ["within_3", "within_5"]
    results = compute_metrics(sample_data, metrics)

    assert "within_3" in results
    assert "within_5" in results
    assert 0 <= results["within_3"] <= 1
    assert 0 <= results["within_5"] <= 1
    assert results["within_5"] >= results["within_3"]  # within_5 应该 >= within_3


def test_compute_with_groupby(sample_data):
    """测试分组计算"""
    metrics = ["mae", "within_3"]
    results = compute_metrics(sample_data, metrics, group_by="version")

    assert "v1" in results
    assert "v2" in results
    assert "mae" in results["v1"]
    assert "within_3" in results["v1"]


def test_out_by_filter(sample_data):
    """测试误差过滤器"""
    filter_func = create_out_by_filter(threshold=3.0)
    filters = [filter_func]

    metrics = ["mae"]
    results = compute_metrics(sample_data, metrics, filters=filters)

    # 过滤后 MAE 应该更小
    unfiltered = compute_metrics(sample_data, metrics)
    assert results["mae"] <= unfiltered["mae"]


def test_snr_filter(sample_data):
    """测试 SNR 过滤器"""
    filter_func = create_snr_filter(threshold=0.6)
    filters = [filter_func]

    metrics = ["mae"]
    results = compute_metrics(sample_data, metrics, filters=filters)

    # 应该能正常计算
    assert "mae" in results


def test_multiple_filters(sample_data):
    """测试多个过滤器组合"""
    filters = [create_out_by_filter(threshold=5.0), create_snr_filter(threshold=0.5)]

    metrics = ["mae", "within_3"]
    results = compute_metrics(sample_data, metrics, filters=filters)

    assert "mae" in results
    assert "within_3" in results


def test_compute_profile_basic(sample_data):
    """测试使用预设组合"""
    results = compute_profile(sample_data, "basic")

    # basic 组合包含 mae, rmse, within_3
    assert "mae" in results
    assert "rmse" in results
    assert "within_3" in results


def test_compute_profile_accuracy(sample_data):
    """测试准确度组合"""
    results = compute_profile(sample_data, "accuracy")

    # accuracy 组合包含更多指标
    assert "mae" in results
    assert "within_3" in results
    assert "within_5" in results
    assert "median_error" in results


def test_compute_profile_with_groupby(sample_data):
    """测试组合 + 分组"""
    results = compute_profile(sample_data, "basic", group_by="version")

    assert "v1" in results
    assert "v2" in results
    assert "mae" in results["v1"]


def test_unknown_metric():
    """测试未知指标"""
    df = pd.DataFrame({"value": [1, 2, 3], "ref": [1, 2, 3]})

    with pytest.raises(ValueError, match="Unknown metric"):
        compute_metrics(df, ["nonexistent_metric"])


def test_unknown_profile():
    """测试未知组合"""
    df = pd.DataFrame({"value": [1, 2, 3], "ref": [1, 2, 3]})

    with pytest.raises(ValueError, match="Unknown profile"):
        compute_profile(df, "nonexistent_profile")


def test_register_custom_metric():
    """测试注册自定义指标"""
    registry = get_registry()

    def std_metric(df):
        return df["value"].std()

    registry.register_metric("test_std", std_metric)

    df = pd.DataFrame({"value": [1, 2, 3, 4, 5], "ref": [1, 2, 3, 4, 5]})
    results = compute_metrics(df, ["test_std"])

    assert "test_std" in results
    assert results["test_std"] > 0


def test_register_custom_profile():
    """测试注册自定义组合"""
    registry = get_registry()
    registry.register_profile("test_profile", ["mae", "rmse"])

    df = pd.DataFrame({"value": [95, 96, 94], "ref": [95, 95, 95]})
    results = compute_profile(df, "test_profile")

    assert "mae" in results
    assert "rmse" in results


def test_empty_dataframe():
    """测试空数据框"""
    df = pd.DataFrame({"value": [], "ref": []})

    results = compute_metrics(df, ["mae"])

    # 空数据应该返回 NaN 或处理
    assert "mae" in results


def test_bias_metric(sample_data):
    """测试偏差指标"""
    results = compute_metrics(sample_data, ["bias"])

    assert "bias" in results
    # 偏差可以是正负值
    assert isinstance(results["bias"], (int, float))


def test_p95_error_metric(sample_data):
    """测试 95 分位误差"""
    results = compute_metrics(sample_data, ["p95_error"])

    assert "p95_error" in results
    assert results["p95_error"] > 0


def test_median_error_metric(sample_data):
    """测试中位数误差"""
    results = compute_metrics(sample_data, ["median_error", "mae"])

    assert "median_error" in results
    assert "mae" in results
    # 中位数误差应该 <= MAE（大部分情况）
