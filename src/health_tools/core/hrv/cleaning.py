"""RRI 序列伪影清洗。

迁移自 ``scripts/utils/cleaning.py``，保持与原始分析一致的 Polar 自适应异常检测
和迭代清洗参数。清洗后的序列保持拍数，便于 RMSSD 与原序列比较。
"""

from __future__ import annotations

import math

import numpy as np

POLAR_LOCAL_WINDOW = 4
POLAR_OUTLIER_ABS_MS = 140
POLAR_OUTLIER_REL = 0.20
POLAR_BASELINE_STABILITY_ABS_MS = 100
POLAR_BASELINE_STABILITY_REL = 0.15
POLAR_MAD_FACTOR = 5.0
POLAR_SPIKE_ABS_MS = 180
POLAR_SPIKE_REL = 0.25
POLAR_SPIKE_MAD_FACTOR = 4.0
POLAR_LONG_BEAT_RATIO = 1.60
POLAR_SHORT_BEAT_RATIO = 0.68
POLAR_SHORT_PAIR_RATIO = 0.72
POLAR_PAIR_SUM_TOL_MS = 140
POLAR_PAIR_SUM_TOL_REL = 0.22
POLAR_CLEANUP_ROUNDS = 2


def _neighbor_stats(
    rr: np.ndarray,
    index: int,
    window: int = POLAR_LOCAL_WINDOW,
    exclude_next: bool = False,
) -> tuple[float, float]:
    """返回 index 附近的局部中位数与 MAD 尺度。"""
    n = len(rr)
    lo = max(0, index - window)
    hi = min(n, index + 1 + window + (1 if exclude_next else 0))
    parts = [rr[lo:index]]
    skip = index + 2 if exclude_next else index + 1
    if skip < hi:
        parts.append(rr[skip:hi])
    neigh = np.concatenate(parts) if parts else np.asarray([], dtype=float)
    if len(neigh) < 4:
        return math.nan, math.nan
    med = float(np.median(neigh))
    mad = float(np.median(np.abs(neigh - med)))
    return med, 1.4826 * mad


def detect_polar_outliers(
    rr: np.ndarray, window: int = POLAR_LOCAL_WINDOW
) -> tuple[np.ndarray, np.ndarray]:
    """检测局部不合理的 RR 值，返回 (flags, baseline)。

    baseline 是建议替换值，供 ``interpolate`` 清洗模式使用。
    """
    values = np.asarray(rr, dtype=float)
    n = len(values)
    flags = np.zeros(n, dtype=bool)
    baseline = np.full(n, np.nan, dtype=float)

    # 规则 1：左右局部基线稳定时，检查当前值是否显著偏离。
    for index in range(n):
        left = values[max(0, index - window) : index]
        right = values[index + 1 : min(n, index + 1 + window)]
        if len(left) < 2 or len(right) < 2:
            continue
        left_med = float(np.median(left))
        right_med = float(np.median(right))
        local_base = (left_med + right_med) / 2.0
        baseline[index] = local_base
        stable_thr = max(POLAR_BASELINE_STABILITY_ABS_MS, POLAR_BASELINE_STABILITY_REL * local_base)
        if abs(left_med - right_med) > stable_thr:
            continue
        neighbors = np.concatenate([left, right])
        med = float(np.median(neighbors))
        mad = float(np.median(np.abs(neighbors - med)))
        robust_sigma = 1.4826 * mad
        outlier_thr = max(
            POLAR_OUTLIER_ABS_MS,
            POLAR_OUTLIER_REL * local_base,
            POLAR_MAD_FACTOR * robust_sigma,
        )
        if abs(float(values[index]) - local_base) > outlier_thr:
            flags[index] = True

    # 规则 2：不要求两侧稳定，识别孤立尖峰。
    for index in range(n):
        med, sigma = _neighbor_stats(values, index, window=window)
        if not math.isfinite(med):
            continue
        if not math.isfinite(baseline[index]):
            baseline[index] = med
        spike_thr = max(
            POLAR_SPIKE_ABS_MS,
            POLAR_SPIKE_REL * med,
            POLAR_SPIKE_MAD_FACTOR * sigma,
        )
        deviation = abs(float(values[index]) - med)
        extreme_ratio = (
            values[index] >= POLAR_LONG_BEAT_RATIO * med
            or values[index] <= POLAR_SHORT_BEAT_RATIO * med
        )
        if deviation > spike_thr and extreme_ratio:
            flags[index] = True

    # 规则 3：两个短 RR 之和接近一个正常 RR，判为多拍。
    for index in range(n - 1):
        med, _sigma = _neighbor_stats(values, index, window=window, exclude_next=True)
        if not math.isfinite(med):
            continue
        first = float(values[index])
        second = float(values[index + 1])
        sum_thr = max(POLAR_PAIR_SUM_TOL_MS, POLAR_PAIR_SUM_TOL_REL * med)
        if (
            first < POLAR_SHORT_PAIR_RATIO * med
            and second < POLAR_SHORT_PAIR_RATIO * med
            and abs((first + second) - med) <= sum_thr
        ):
            flags[index] = True
            flags[index + 1] = True
            baseline[index] = med
            baseline[index + 1] = med

    return flags, baseline


def cleanup(
    rr: np.ndarray,
    mode: str = "interpolate",
    rounds: int = POLAR_CLEANUP_ROUNDS,
) -> tuple[np.ndarray, int]:
    """迭代清洗 RRI 序列，返回 (cleaned, cleaned_count)。

    ``mode="drop"`` 直接剔除异常拍；``mode="interpolate"`` 用局部基线替换，
    保持拍数，使 RMSSD 与原始序列可比。
    """
    array = np.asarray(rr, dtype=float)
    if array.size == 0:
        return array.copy(), 0
    total = 0
    for _ in range(rounds):
        flags, baseline = detect_polar_outliers(array)
        if not np.any(flags):
            break
        total += int(np.sum(flags))
        if mode == "drop":
            array = array[~flags]
            continue
        cleaned = array.copy()
        replace_mask = flags & np.isfinite(baseline)
        cleaned[replace_mask] = baseline[replace_mask]
        keep_mask = ~flags | replace_mask
        array = cleaned[keep_mask]
    return np.asarray(array, dtype=float), total
