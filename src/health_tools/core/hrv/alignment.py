"""DP 分段对齐与基础 HRV 指标。

迁移自 ``scripts/utils/alignment.py``：先对 Device 和 Polar 各自做可选的
interpolate 伪影清洗，再以固定拍数分段搜索局部 lag，跨段用连续性惩罚平滑，
最后可选裁剪首尾不可对齐段。
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .cleaning import cleanup

DEFAULT_S = 25
DEFAULT_LAM = 4.0
DEFAULT_MAE_BAD = 22.0
DEFAULT_LAG_RANGE = 150
MIN_SEGMENT_BEATS = 15


def rmssd(values: Sequence[float]) -> float:
    """相邻 RR 差值的均方根。"""
    array = np.asarray(values, dtype=float)
    if len(array) < 2:
        return float("nan")
    return float(np.sqrt(np.mean(np.diff(array) ** 2)))


def local_median(sequence: Sequence[float], index: int, window: int = 3) -> float:
    """局部中位数，排除 index 自身。"""
    values = np.asarray(sequence, dtype=float)
    n = len(values)
    lo = max(0, index - window)
    hi = min(n, index + window + 1)
    neighbors = np.concatenate([values[lo:index], values[index + 1 : hi]])
    return float(np.median(neighbors)) if len(neighbors) else float("nan")


def _dp_seg_align(
    device: np.ndarray,
    polar: np.ndarray,
    segment_beats: int,
    lam: float = DEFAULT_LAM,
    lag_range: int = DEFAULT_LAG_RANGE,
    min_seg: int = MIN_SEGMENT_BEATS,
) -> Tuple[List[Tuple[int, int]], Optional[List[int]]]:
    n = len(device)
    segments = [(start, min(n, start + segment_beats)) for start in range(0, n, segment_beats)]
    count = len(segments)
    if count == 0:
        return segments, None
    lags = np.arange(-lag_range, lag_range + 1)
    lag_count = len(lags)
    cost = np.full((count, lag_count), np.inf)
    for index, (start, end) in enumerate(segments):
        if end - start < min_seg:
            continue
        for lag_index in range(lag_count):
            lag = int(lags[lag_index])
            device_start, device_end = start + lag, end + lag
            if device_start < 0 or device_end > n:
                continue
            current = device[device_start:device_end]
            reference = polar[start:end]
            if len(current) != len(reference):
                continue
            cost[index, lag_index] = float(np.mean(np.abs(current - reference)))

    dp = cost[0].copy()
    parent = np.zeros((count, lag_count), dtype=int)
    for index in range(1, count):
        new_dp = np.full(lag_count, np.inf)
        for lag_index in range(lag_count):
            if not np.isfinite(cost[index, lag_index]):
                continue
            transition = dp + lam * np.abs(lags - lags[lag_index])
            best = int(np.argmin(transition))
            new_dp[lag_index] = cost[index, lag_index] + transition[best]
            parent[index, lag_index] = best
        dp = new_dp

    last = int(np.argmin(dp))
    path = [last]
    for index in range(count - 1, 0, -1):
        last = int(parent[index][last])
        path.append(last)
    path.reverse()
    return segments, [int(lags[item]) for item in path]


def segment_align(
    device: Sequence[float],
    polar_raw: Sequence[float],
    segment_beats: int = DEFAULT_S,
    lam: float = DEFAULT_LAM,
    *,
    clean: bool = True,
    trim: bool = True,
    mae_bad: float = DEFAULT_MAE_BAD,
    lag_range: int = DEFAULT_LAG_RANGE,
) -> Dict[str, Any]:
    """分段对齐主函数。

    返回字典包含 ``device_aligned``、``polar_aligned``、逐段指标 ``segs``、
    对齐后段边界 ``seg_meta``、裁剪段数 ``trimmed``，以及清洗后的完整序列。
    """
    device_array = np.asarray(device, dtype=float)
    polar_array = np.asarray(polar_raw, dtype=float)
    if clean:
        device_clean, _ = cleanup(device_array, mode="interpolate")
        polar_clean, _ = cleanup(polar_array, mode="interpolate")
    else:
        device_clean = device_array.copy()
        polar_clean = polar_array.copy()

    empty = np.asarray([], dtype=float)
    if len(device_clean) < MIN_SEGMENT_BEATS or len(polar_clean) < MIN_SEGMENT_BEATS:
        return {
            "device_aligned": empty,
            "polar_aligned": empty,
            "segs": [],
            "seg_meta": [],
            "trimmed": 0,
            "device_clean": device_clean,
            "polar_clean": polar_clean,
        }

    segments, lags = _dp_seg_align(
        device_clean,
        polar_clean,
        segment_beats,
        lam=lam,
        lag_range=lag_range,
    )
    if lags is None:
        return {
            "device_aligned": empty,
            "polar_aligned": empty,
            "segs": [],
            "seg_meta": [],
            "trimmed": 0,
            "device_clean": device_clean,
            "polar_clean": polar_clean,
        }

    aligned_device: List[np.ndarray] = []
    aligned_polar: List[np.ndarray] = []
    rows: List[Dict[str, float]] = []
    for (start, end), lag in zip(segments, lags):
        device_start, device_end = start + lag, end + lag
        if device_start < 0 or device_end > len(device_clean):
            continue
        current_device = device_clean[device_start:device_end]
        current_polar = polar_clean[start:end]
        if len(current_device) != len(current_polar) or len(current_device) < MIN_SEGMENT_BEATS:
            continue
        raw_device = device_array[device_start:device_end]
        raw_polar = polar_array[start:end]
        if len(raw_device) == len(current_device) and len(raw_polar) == len(current_polar):
            mae_raw = float(np.mean(np.abs(raw_device - raw_polar)))
        else:
            mae_raw = float("nan")
        rows.append(
            {
                "lag": float(lag),
                "n": float(len(current_device)),
                "mae_c": float(np.mean(np.abs(current_device - current_polar))),
                "mae_r": mae_raw,
                "abs_dR": abs(rmssd(current_device) - rmssd(current_polar)),
                "rmd": rmssd(current_device),
                "rmp": rmssd(current_polar),
            }
        )
        aligned_device.append(current_device)
        aligned_polar.append(current_polar)

    trimmed = 0
    if trim and rows:
        bad = [
            index
            for index, row in enumerate(rows)
            if row["mae_c"] > mae_bad or abs(row["lag"]) >= lag_range - 5
        ]
        bad_set = set(bad)
        low = 0
        while low < len(rows) and low in bad_set:
            low += 1
        high = len(rows)
        while high - 1 >= low and (high - 1) in bad_set:
            high -= 1
        trimmed = len(rows) - (high - low)
        rows = rows[low:high]
        aligned_device = aligned_device[low:high]
        aligned_polar = aligned_polar[low:high]

    seg_meta: List[Tuple[int, int, int, int]] = []
    cursor = 0
    for row in rows:
        length = int(row["n"])
        seg_meta.append((cursor, cursor + length, int(row["lag"]), length))
        cursor += length

    return {
        "device_aligned": (np.concatenate(aligned_device) if aligned_device else empty),
        "polar_aligned": (np.concatenate(aligned_polar) if aligned_polar else empty),
        "segs": rows,
        "seg_meta": seg_meta,
        "trimmed": trimmed,
        "device_clean": device_clean,
        "polar_clean": polar_clean,
    }


def group_metrics(device: Sequence[float], polar: Sequence[float]) -> Dict[str, float]:
    """整组指标：MAE、RMSSD(device/polar) 与 |ΔRMSSD|。"""
    length = min(len(device), len(polar))
    device_array = np.asarray(device[:length], dtype=float)
    polar_array = np.asarray(polar[:length], dtype=float)
    if length == 0:
        return {
            "n": 0,
            "mae": float("nan"),
            "rmd": float("nan"),
            "rmp": float("nan"),
            "dR": float("nan"),
        }
    device_rmssd = rmssd(device_array)
    polar_rmssd = rmssd(polar_array)
    return {
        "n": int(length),
        "mae": float(np.mean(np.abs(device_array - polar_array))),
        "rmd": device_rmssd,
        "rmp": polar_rmssd,
        "dR": abs(device_rmssd - polar_rmssd),
    }


def summarize_test(result: Mapping[str, Any]) -> Optional[Dict[str, float]]:
    """逐段指标汇总，保留给实验和报告复用。"""
    segments = result.get("segs") or []
    if not segments:
        return None
    mae_values = np.asarray([row["mae_c"] for row in segments], dtype=float)
    dr_values = np.asarray([row["abs_dR"] for row in segments], dtype=float)
    raw_values = np.asarray(
        [row["mae_r"] for row in segments if row["mae_r"] == row["mae_r"]], dtype=float
    )
    return {
        "n_seg": float(len(segments)),
        "trimmed": float(result.get("trimmed", 0)),
        "mae_c_mean": float(mae_values.mean()),
        "mae_c_max": float(mae_values.max()),
        "mae_c_lt15": float(np.mean(mae_values < 15)),
        "mae_r_lt15": float(np.mean(raw_values < 15)) if len(raw_values) else float("nan"),
        "dR_lt6": float(np.mean(dr_values < 6)),
        "dR_lt3": float(np.mean(dr_values < 3)),
        "dR_med": float(np.median(dr_values)),
    }
