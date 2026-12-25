"""基于已确认的身份及时钟合同配对，不跨区间填充。"""

from bisect import bisect_left
from collections import Counter
from decimal import Decimal

from health_tools.core.alignment import decimal_value

SCALES = {"s": 1000, "ms": 1, "us": Decimal("0.001")}


def _time(value, scale):
    number = decimal_value(value)
    if number is None:
        raise ValueError("时间列包含无效值")
    return number * SCALES[scale]


def map_reference(source, reference, identity, spec, segments):
    """保留原始顺序。拒绝同距、重复及多对一的歧义配对。"""
    for field in ("subject", "test_id", "device", "origin", "unit"):
        if not identity.get(field) or identity[field] != spec.get(field):
            raise ValueError(f"金标身份或单位未确认或冲突 {field}")
    if spec.get("time_unit") not in SCALES or identity.get("time_unit") not in SCALES:
        raise ValueError("时间单位未确认")
    delay = decimal_value(spec.get("delay_ms"))
    tolerance = decimal_value(spec.get("tolerance_ms"))
    drift = decimal_value(spec.get("drift_ppm"))
    if delay is None or drift is None or tolerance is None or tolerance < 0 or drift <= -1000000:
        raise ValueError("请核对延迟、漂移和时间容差")
    if (delay or drift) and not spec.get("clock_source"):
        raise ValueError("缺少时钟补偿依据")
    times = [_time(v, identity["time_unit"]) for v in source[identity["time_column"]]]
    stamps = [
        (_time(v, spec["time_unit"]) - delay) / (1 + drift / 1000000)
        for v in reference[spec["time_column"]]
    ]
    if any(a > b for a, b in zip(stamps, stamps[1:])):
        raise ValueError("参考时间回退，需先分离测试")
    if any(a > b for a, b in zip(times, times[1:])):
        raise ValueError("原始时间回退，需独立确认各测试的时间原点")
    counts = Counter(stamps)
    candidates = []
    values = list(reference[spec["column"]])
    predictions = list(source[identity["prediction"]])
    freeze = decimal_value(spec.get("freeze_ms")) if "freeze_ms" in spec else None
    frozen = set()
    if "freeze_ms" in spec:
        if not freeze or freeze <= 0:
            raise ValueError("冻结时长需大于零")
        start = 0
        for end in range(1, len(values) + 1):
            if end == len(values) or decimal_value(values[start]) != decimal_value(values[end]):
                if stamps[end - 1] - stamps[start] >= freeze:
                    frozen.update(range(start, end))
                start = end
    reference_invalid = {decimal_value(v) for v in spec.get("invalid_codes", [0])}
    prediction_invalid = {decimal_value(v) for v in identity.get("invalid_codes", [0])}
    for segment in segments:
        start, end = segment["start_row"], segment["end_row"]
        for i in range(start, end):
            pos = bisect_left(stamps, times[i])
            options = [
                (abs(stamps[j] - times[i]), j)
                for j in (pos - 1, pos)
                if 0 <= j < len(stamps) and abs(stamps[j] - times[i]) <= tolerance
            ]
            if len(segments) > 1:
                options = [
                    (d, j) for d, j in options if times[start] <= stamps[j] <= times[end - 1]
                ]
            ambiguous = len(options) == 2 and options[0][0] == options[1][0]
            j = min(options)[1] if options else None
            if j is not None and counts[stamps[j]] > 1:
                ambiguous = True
            candidates.append((segment["segment_id"], i, j, ambiguous))
    uses = Counter(j for _, _, j, _ in candidates if j is not None)
    rows = []
    differences = []
    for segment_id, i, j, ambiguous in candidates:
        ref = decimal_value(values[j]) if j is not None else None
        pred = decimal_value(predictions[i])
        status = "paired"
        if j is None:
            status = "missing"
        elif ambiguous or uses[j] > 1:
            status = "ambiguous"
        elif ref is None or ref in reference_invalid:
            status = "invalid_reference"
        elif j in frozen:
            status = "frozen_reference"
        elif pred is None or pred in prediction_invalid:
            status = "invalid_prediction"
        else:
            differences.append(abs(pred - ref))
        rows.append(
            dict(
                test_id=identity["test_id"],
                segment_id=segment_id,
                source_row=i + 1,
                target_row=i + 1,
                reference_row=None if j is None else j + 1,
                time_ms=str(times[i]),
                reference_ms=None if j is None else str(stamps[j]),
                reference=ref,
                prediction=pred,
                status=status,
            )
        )
    return (
        dict(
            samples=len(differences),
            total=len(rows),
            counts=dict(Counter(r["status"] for r in rows)),
            duplicate_times=sum(n - 1 for n in counts.values()),
            repeated_values=sum(a == b for a, b in zip(values, values[1:])),
            mae=str(sum(differences) / len(differences)) if differences else None,
        ),
        rows,
    )
