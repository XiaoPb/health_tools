"""HRV 分段对齐、剔除与达标判定测试。"""

from __future__ import annotations

import numpy as np
import pytest

from health_tools.core.hrv.alignment import segment_align
from health_tools.core.hrv.models import HrvRecord, HrvSummary
from health_tools.core.hrv.pipeline import process_pair
from health_tools.models.rules import (
    HrvAlignmentRule,
    HrvArtifactsRule,
    HrvCriterionRule,
    HrvInputsRule,
    HrvRule,
)


def _rr(count: int = 200, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    index = np.arange(count)
    return 800 + 35 * np.sin(index / 9.0) + rng.normal(0, 4, count)


def _rule(**kwargs) -> HrvRule:
    return HrvRule(
        inputs=HrvInputsRule(mode="prealigned", path_regex=r"(?P<name>[^/]+)_prealigned\.csv"),
        criteria=[
            HrvCriterionRule(metric="mae", op="<", threshold=15),
            HrvCriterionRule(metric="abs_rmssd_diff", op="<=", threshold=6, pass_ratio=0.9),
        ],
        alignment=HrvAlignmentRule(segment_beats=30, clean=False, trim=False),
        artifacts=HrvArtifactsRule(residual_ms=40),
        **kwargs,
    )


def test_segment_align_recovers_positive_lag():
    device = _rr()
    polar = np.concatenate([device[5:], np.repeat(device[-1], 5)])

    result = segment_align(
        device,
        polar,
        segment_beats=40,
        clean=False,
        trim=False,
        lag_range=20,
    )

    aligned_device = result["device_aligned"]
    aligned_polar = result["polar_aligned"]
    assert len(aligned_device) > 100
    assert len(aligned_device) == len(aligned_polar)
    assert float(np.median(np.abs(aligned_device - aligned_polar))) < 1.0


def test_process_pair_passes_lenient_criteria():
    device = _rr()
    polar = device + np.random.default_rng(9).normal(0, 2, len(device))

    record = process_pair("坐_1", "坐", device, polar, _rule())

    assert record.n > 100
    assert record.mae1 < 15
    assert record.dR1 <= 6
    assert all(record.criterion_pass.values())
    assert record.overall_pass
    assert record.conclusion == "达标"
    assert record.aligned_device is not None
    assert record.final_device is not None


def test_process_pair_fails_strict_criteria():
    device = _rr()
    polar = device + 20
    rule = HrvRule(criteria=[HrvCriterionRule(metric="mae", op="<", threshold=1)])

    record = process_pair("坐_1", "坐", device, polar, rule)

    assert not record.overall_pass
    assert record.conclusion == "未达标"


def test_artifact_removal_drops_mismatched_beats():
    device = _rr()
    polar = device.copy()
    for index in (40, 80, 120):
        device[index] += 300

    record = process_pair("坐_1", "坐", device, polar, _rule())

    assert 0 < record.n_art < record.n
    assert record.dR1 <= record.dR0
    assert len(record.final_device) == record.n - record.n_art


def test_short_sequence_cannot_align():
    with pytest.raises(ValueError, match="分段对齐后没有有效数据"):
        process_pair("短", "数据", np.full(10, 800.0), np.full(10, 800.0), _rule())


def _record(name: str, delta: float) -> HrvRecord:
    return HrvRecord(
        name=name,
        category="坐",
        device_source="d",
        polar_source="p",
        n=100,
        n_art=0,
        mae0=1.0,
        mae1=1.0,
        rmd0=40.0,
        rmp0=40.0,
        rmd1=40.0 + delta,
        rmp1=40.0,
        dR0=delta,
        dR1=delta,
    )


def test_criterion_pass_ratio_uses_file_counts():
    records = [_record(f"坐_{index}", 1.0) for index in range(9)]
    records.append(_record("坐_9", 10.0))
    criterion = HrvCriterionRule(metric="abs_rmssd_diff", op="<=", threshold=6, pass_ratio=0.9)
    summary = HrvSummary(records=records, criteria=[criterion])

    assert summary.criterion_passed_count(criterion) == 9
    assert summary.criterion_overall_passed(criterion)
    assert summary.overall_pass


def test_criterion_pass_ratio_fails_below_target():
    records = [_record(f"坐_{index}", 1.0) for index in range(8)]
    records.extend(_record(f"躺_{index}", 10.0) for index in range(2))
    criterion = HrvCriterionRule(metric="abs_rmssd_diff", op="<=", threshold=6, pass_ratio=0.9)
    summary = HrvSummary(records=records, criteria=[criterion])

    assert not summary.criterion_overall_passed(criterion)
    assert not summary.overall_pass


def test_missing_metric_fails_criterion():
    record = _record("坐_1", 1.0)
    record.mae1 = float("nan")
    criterion = HrvCriterionRule(metric="mae", op="<", threshold=15)

    assert not criterion.matches(record.metric("mae"))
