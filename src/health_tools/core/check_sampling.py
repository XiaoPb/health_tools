"""原始 check 数据按采样率抽取秒级样本。"""

from typing import Optional

import numpy as np
import pandas as pd


def normalize_frame_rate(sample_rate: float) -> int:
    value = float(sample_rate)
    if not np.isfinite(value) or value <= 0 or not value.is_integer():
        raise ValueError("sample_rate 必须是正整数")
    return int(value)


def predict_sample_rate_from_timestamp(
    frame: pd.DataFrame,
    *,
    timestamp_column: str,
    intervals_ms: Optional[pd.Series] = None,
) -> Optional[int]:
    """根据毫秒时间戳间隔估算原始采样率。"""
    if intervals_ms is None and timestamp_column not in frame.columns:
        return None
    if intervals_ms is None:
        timestamp = pd.to_numeric(frame[timestamp_column], errors="coerce")
        intervals = timestamp.diff().to_numpy(dtype=float)
    else:
        intervals = intervals_ms.to_numpy(dtype=float)
    intervals = intervals[np.isfinite(intervals) & (intervals > 0)]
    if intervals.size == 0:
        return None
    interval_ms = float(np.median(intervals))
    if interval_ms <= 0:
        return None
    predicted = int(round(1000.0 / interval_ms))
    return predicted if predicted > 0 else None


def build_sample_positions(
    frame: pd.DataFrame, *, sample_rate: float, online_column: str
) -> np.ndarray:
    rate = normalize_frame_rate(sample_rate)
    if online_column not in frame.columns:
        raise ValueError(f"缺少秒采样列: {online_column}")
    online = pd.to_numeric(frame[online_column], errors="coerce")
    values = online.to_numpy(dtype=float, na_value=np.nan)
    valid = np.isfinite(values) & (values != 0)
    starts = np.flatnonzero(valid)
    if starts.size == 0:
        return np.empty(0, dtype=np.int64)
    return np.arange(starts[0], len(frame), rate, dtype=np.int64)


def sample_check_seconds(
    frame: pd.DataFrame,
    *,
    positions: np.ndarray,
    timestamp_column: str,
    ref_column: str,
    online_column: str,
    comp_column: Optional[str],
) -> pd.DataFrame:
    required = (timestamp_column, ref_column, online_column)
    missing = [column for column in required if column not in frame.columns]
    if missing:
        raise ValueError("缺少秒采样列: " + ", ".join(missing))
    evidence = pd.DataFrame(
        {
            "time": frame[timestamp_column],
            "ref": frame[ref_column],
            "online": frame[online_column],
            "comp": (
                frame[comp_column]
                if comp_column and comp_column in frame.columns
                else pd.Series(pd.NA, index=frame.index, dtype="object")
            ),
        },
        index=frame.index,
    )
    return evidence.iloc[np.asarray(positions, dtype=np.int64)]


def rate_evidence(frame, intervals, frame_column):
    """按连续设备帧核实间隔，保留持续变化的原始行边界，避免取整。"""
    data = dict(
        expected_hz=25,
        detected_hz=None,
        run_hz=None,
        rate_source="项目默认",
        rate_note="未核实频率，跑库未执行",
    )
    if intervals is None or len(intervals) < 4:
        return data
    delta = intervals.to_numpy(dtype=float)
    rows = frame.index.get_indexer(intervals.index)
    if frame_column and frame_column in frame:
        steps = (
            pd.to_numeric(frame[frame_column], errors="coerce")
            .diff()
            .reindex(intervals.index)
            .to_numpy()
        )
        if len(steps) == len(delta):
            rows = rows[steps == 1]
            delta = delta[steps == 1]
    if len(delta) < 4:
        return data
    median = np.nanmedian(delta)
    # 连续至少十个间隔与全局中位数相差超过 10% 时保留候选边界。
    # 短时抖动及单个丢帧间隔不划分测试。
    changed = (np.abs(delta - median) > max(2, median * 0.1)) & (delta > 0)
    boundaries = np.flatnonzero(np.diff(np.r_[False, changed, False]))
    spans = [
        (int(rows[a]), int(rows[b - 1]) + 1) for a, b in boundaries.reshape(-1, 2) if b - a >= 10
    ]
    if spans:
        data.update(
            rate_source="时间戳冲突",
            rate_note="存在持续间隔变化，暂停自动跑库",
            rate_change_rows=spans,
        )
        return data
    if (
        not np.isfinite(median)
        or median <= 0
        or np.mean(np.abs(delta - median) <= max(1, median * 0.05)) < 0.90
    ):
        data.update(rate_source="时间戳冲突", rate_note="间隔不稳定或批量上报，暂停自动跑库")
        return data
    hz = 1000 / median
    data.update(
        detected_hz=hz,
        rate_source="时间戳中位数",
        rate_note=("偏离理论频率，" if hz != 25 else "") + "跑库未执行",
    )
    return data
