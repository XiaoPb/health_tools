"""对齐后不一致拍与单序列伪影定位。

迁移自 ``scripts/utils/artifacts.py``。主判据是 Device/Polar 残差过大，
辅判据为漏拍、多拍和异位；所有判据均可独立关闭。命中位置在两侧同步删除，
以保持 Device/Polar 逐拍配对。
"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

RES_THR_MS = 40.0
MISSED_RATIO = 1.6
SHORT_RATIO = 0.72
ECT_DIFF_MS = 120.0
ECT_RATIO = 0.35


def _local_median(sequence: np.ndarray, index: int, window: int = 3) -> float:
    n = len(sequence)
    lo = max(0, index - window)
    hi = min(n, index + window + 1)
    neighbors = np.concatenate([sequence[lo:index], sequence[index + 1 : hi]])
    return float(np.median(neighbors)) if len(neighbors) else float("nan")


def detect_artifacts(
    device: Sequence[float],
    polar: Sequence[float],
    *,
    use_residual: bool = True,
    use_missed: bool = True,
    use_extra: bool = True,
    use_ectopic: bool = True,
    res_thr_ms: float = RES_THR_MS,
    missed_ratio: float = MISSED_RATIO,
    short_ratio: float = SHORT_RATIO,
    ect_diff_ms: float = ECT_DIFF_MS,
    ect_ratio: float = ECT_RATIO,
) -> Tuple[np.ndarray, List[str]]:
    """对齐后双序列伪影定位，返回 (mask, kinds)。

    主判据 ``use_residual``：``|device-polar| > res_thr_ms``，表示两设备在该拍
    不一致，至少一侧检测错误。辅判据分别检查漏拍、多拍和异位。
    """
    length = min(len(device), len(polar))
    device_array = np.asarray(device[:length], dtype=float)
    polar_array = np.asarray(polar[:length], dtype=float)
    mask = np.zeros(length, dtype=bool)
    kinds: List[str] = [""] * length
    residual = np.abs(device_array - polar_array)

    if use_residual:
        for index in range(length):
            if residual[index] > res_thr_ms:
                mask[index] = True
                kinds[index] = f"res{residual[index]:.0f}ms"

    for side, sequence in (("dev", device_array), ("pol", polar_array)):
        for index in range(length):
            if mask[index]:
                continue
            median = _local_median(sequence, index)
            if not np.isfinite(median) or median <= 0:
                continue
            if use_missed and sequence[index] > missed_ratio * median:
                mask[index] = True
                kinds[index] = f"{side}missed({sequence[index]:.0f}/{median:.0f})"
                continue
            if use_ectopic:
                neighbor_diff = (
                    abs(sequence[index] - sequence[index - 1]) if index > 0 else 0.0
                ) + (abs(sequence[index + 1] - sequence[index]) if index < length - 1 else 0.0)
                if neighbor_diff > ect_diff_ms and (
                    sequence[index] > median * (1 + ect_ratio)
                    or sequence[index] < median * (1 - ect_ratio)
                ):
                    mask[index] = True
                    kinds[index] = f"{side}ect({sequence[index]:.0f}/{median:.0f})"

    if use_extra:
        for side, sequence in (("dev", device_array), ("pol", polar_array)):
            for index in range(length - 1):
                if mask[index] or mask[index + 1]:
                    continue
                lo = max(0, index - 3)
                hi = min(length, index + 5)
                neighbors = np.concatenate([sequence[lo:index], sequence[index + 2 : hi]])
                median = float(np.median(neighbors)) if len(neighbors) else float("nan")
                if not np.isfinite(median):
                    continue
                if (
                    sequence[index] < short_ratio * median
                    and sequence[index + 1] < short_ratio * median
                    and abs(sequence[index] + sequence[index + 1] - median) < 0.25 * median
                ):
                    mask[index] = True
                    mask[index + 1] = True
                    kinds[index] = kinds[index + 1] = f"{side}extra"
    return mask, kinds


def hrv_artifacts(
    sequence: Sequence[float],
    *,
    use_missed: bool = True,
    use_extra: bool = True,
    use_ectopic: bool = True,
) -> Tuple[np.ndarray, List[str]]:
    """单序列 HRV 伪影规则，返回 (mask, kinds)。"""
    values = np.asarray(sequence, dtype=float)
    n = len(values)
    mask = np.zeros(n, dtype=bool)
    kinds: List[str] = [""] * n
    global_median = float(np.median(values)) if n else 0.0

    def local_med(index: int, exclude_next: bool) -> float:
        lo = max(0, index - 3)
        hi = min(n, index + 4)
        if exclude_next:
            neighbors = np.concatenate([values[lo:index], values[index + 2 : hi]])
        else:
            neighbors = np.concatenate([values[lo:index], values[index + 1 : hi]])
        return float(np.median(neighbors)) if len(neighbors) else global_median

    if use_missed:
        for index in range(n):
            median = local_med(index, False)
            if values[index] > 1.6 * median:
                mask[index] = True
                kinds[index] = f"missed({values[index]:.0f}/med{median:.0f})"
    if use_extra:
        for index in range(n - 1):
            median = local_med(index, True)
            if (
                not mask[index]
                and values[index] < 0.72 * median
                and values[index + 1] < 0.72 * median
                and abs(values[index] + values[index + 1] - median) < 0.25 * median
            ):
                mask[index] = True
                mask[index + 1] = True
                kinds[index] = kinds[index + 1] = (
                    f"extra({values[index]:.0f}+{values[index + 1]:.0f}~{median:.0f})"
                )
    if use_ectopic:
        differences = np.abs(np.diff(values))
        for index in range(n):
            if mask[index]:
                continue
            median = local_med(index, False)
            neighbor_diff = (differences[index - 1] if index > 0 else 0.0) + (
                differences[index] if index < n - 1 else 0.0
            )
            if neighbor_diff > 120 and (
                values[index] > 1.35 * median or values[index] < 0.65 * median
            ):
                mask[index] = True
                kinds[index] = f"ectopic({values[index]:.0f}/med{median:.0f})"
    return mask, kinds


def remove_mismatched(
    device: Sequence[float],
    polar: Sequence[float],
    *,
    remove: bool = True,
    **kwargs: Any,
) -> Dict[str, Any]:
    """统一剔除入口；``remove=False`` 时原样返回。"""
    device_array = np.asarray(device, dtype=float)
    polar_array = np.asarray(polar, dtype=float)
    length = min(len(device_array), len(polar_array))
    device_array = device_array[:length]
    polar_array = polar_array[:length]
    if not remove:
        return {
            "dev2": device_array,
            "pol2": polar_array,
            "mask": np.zeros(length, dtype=bool),
            "kinds": [""] * length,
            "n_art": 0,
        }
    mask, kinds = detect_artifacts(device_array, polar_array, **kwargs)
    return {
        "dev2": device_array[~mask],
        "pol2": polar_array[~mask],
        "mask": mask,
        "kinds": kinds,
        "n_art": int(mask.sum()),
    }
