"""按原始行顺序识别采集边界。只有显式重启才增加测试计数。"""

from decimal import Decimal, InvalidOperation
from math import isfinite

import pandas as pd


def _number(value):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def sessionize(
    frame: pd.DataFrame,
    test_id: str = "sample",
    *,
    frame_column: str | None = "FRAME_ID",
    time_column: str | None = "TimeStamp",
    reset_column: str | None = None,
    modulus: int | None = None,
    step: int = 1,
    max_gap: float | None = None,
    allowed_missing: int = 0,
) -> list[dict]:
    """返回不重叠的连续区间。允许的缺口仍分段，绝不跨缺口插值。"""
    if step <= 0 or (modulus is not None and modulus <= step) or allowed_missing < 0:
        raise ValueError("帧步长、计数模数或容许缺帧数无效")
    if max_gap is not None and (not isfinite(max_gap) or max_gap <= 0 or not time_column):
        raise ValueError("时间断点需要时间列和正的最大间隔")
    for column in (frame_column, time_column, reset_column):
        if column and column not in frame.columns:
            raise ValueError(f"缺少分段列 {column}")
    if not test_id.strip():
        raise ValueError("测试编号不能为空")
    ids = frame[frame_column].tolist() if frame_column else [None] * len(frame)
    times = frame[time_column].tolist() if time_column else [None] * len(frame)
    resets = frame[reset_column].tolist() if reset_column else [0] * len(frame)
    segments: list[dict] = []
    session = 1
    previous = last_time = None
    for pos, (raw, stamp, reset) in enumerate(zip(ids, times, resets)):
        current, now = _number(raw), _number(stamp)
        if current is not None and (
            current != int(current) or current < 0 or (modulus and current >= modulus)
        ):
            current = None
        if str(reset).strip().lower() not in {"0", "1", "true", "false", "0.0", "1.0"}:
            raise ValueError(f"第 {pos + 1} 行重启标记无效")
        restart = pos > 0 and str(reset).strip().lower() in {"1", "true", "1.0"}
        reasons = []
        missing = 0
        wrapped = False
        if restart:
            session += 1
            reasons.append("reset")
        if frame_column and current is None:
            reasons.append("invalid_frame")
        if time_column and now is None:
            reasons.append("invalid_time")
        if pos and not restart:
            if frame_column and previous is None or time_column and last_time is None:
                reasons.append("after_invalid")
            if current is not None and previous is not None:
                delta = int(current - previous)
                if delta < 0 and modulus and previous + step >= modulus:
                    delta += modulus
                    wrapped = True
                if delta == 0:
                    reasons.append("duplicate")
                elif delta < 0:
                    reasons.append("reverse")
                elif delta % step:
                    reasons.append("unexpected_step")
                elif delta > step:
                    missing = delta // step - 1
                    reasons.append("gap")
            if now is not None and last_time is not None:
                interval = now - last_time
                if interval <= 0:
                    reasons.append("time_reverse" if interval < 0 else "time_duplicate")
                elif max_gap is not None and interval > Decimal(str(max_gap)):
                    reasons.append("time_gap")
        if not pos or reasons:
            segments.append(
                dict(
                    test_id=test_id,
                    session=session,
                    segment_id=f"{test_id}:{session}:{pos}",
                    start_row=pos,
                    reasons=reasons,
                    missing=missing,
                    wrap_rows=[],
                    tolerated=reasons == ["gap"] and missing <= allowed_missing,
                    first_frame=int(current) if current is not None else None,
                    first_time=str(now) if now is not None else None,
                )
            )
        segment = segments[-1]
        if wrapped:
            segment["wrap_rows"].append(pos)
        segment.update(
            end_row=pos + 1,
            last_frame=int(current) if current is not None else None,
            last_time=str(now) if now is not None else None,
        )
        previous, last_time = current, now
    return segments
