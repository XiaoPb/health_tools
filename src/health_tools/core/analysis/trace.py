"""沿已声明的采集链核验列值，并关联逐拍原波证据。"""

from bisect import bisect_left
from collections import Counter

from health_tools.core.alignment import decimal_value


def compare_mapping(raw, converted, spec, test_id, segments):
    """仅在身份、行键和实际读取列可核实时确认错列。"""
    if not spec.get("source") or spec.get("test_id") != test_id:
        raise ValueError("缺少映射来源或测试不一致")
    keys = spec["keys"]
    if not keys or raw.duplicated(keys).any() or converted.duplicated(keys).any():
        raise ValueError("需提供唯一的行映射键")
    if not raw[keys].equals(converted[keys]) or raw[keys].eq("").any().any():
        raise ValueError("目标行顺序或映射键不符")
    findings = []
    for mapping in spec["columns"]:
        expected, actual, target = (mapping[k] for k in ("expected", "actual", "target"))
        scale = decimal_value(mapping.get("scale", 1))
        if not scale:
            raise ValueError("缩放比例无效")
        expected_values = list(map(decimal_value, raw[expected]))
        actual_values = list(map(decimal_value, raw[actual]))
        observed = list(map(decimal_value, converted[target]))
        for block in segments:
            last = None
            for pos in range(block["start_row"], block["end_row"]):
                desired, read, value = expected_values[pos], actual_values[pos], observed[pos]
                if desired is None or value is None:
                    state = "insufficient"
                elif desired * scale == value:
                    continue
                elif actual != expected and read is not None and read * scale == value:
                    state = "confirmed_wrong_column"
                else:
                    state = "unexplained_difference"
                if last and last["status"] == state and last["end_row"] == pos:
                    last["end_row"] += 1
                    last["count"] += 1
                else:
                    last = dict(
                        test_id=test_id,
                        stage=spec.get("stage", "conversion"),
                        segment_id=block["segment_id"],
                        start_row=pos,
                        end_row=pos + 1,
                        first_key="|".join(str(raw[k].iloc[pos]) for k in keys),
                        count=1,
                        expected_column=expected,
                        actual_column=actual,
                        target=target,
                        expected_value=desired,
                        read_value=read,
                        observed=value,
                        status=state,
                        evidence=spec["source"],
                    )
                    findings.append(last)
    return sorted(findings, key=lambda x: x["start_row"])


def link_events(raw, events, spec, test_id, segments):
    """按同一时钟上的时间锚点匹配绿色通道峰。重复、歧义及跨断点候选均不配对。"""
    from health_tools.core.analysis.signal_windows import analyze_windows
    from health_tools.models.rules import AnalysisRule

    if not spec.get("clock_source") or spec.get("test_id") != test_id:
        raise ValueError("缺少共同时间基准或测试标识不匹配")
    rate = float(spec["sample_rate"])
    tolerance = decimal_value(spec["tolerance_ms"])
    delay = decimal_value(spec.get("delay_ms", 0))
    if not rate > 8 or tolerance is None or tolerance < 0 or delay is None:
        raise ValueError("时间或采样率配置无效")
    clock = spec["time_ms"]
    times = list(map(decimal_value, raw[clock]))
    if None in times or any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError("原波时间轴须为单调递增的毫秒时间")
    channel = spec["green"]
    axes = spec.get("acc", [])
    selected = events[(events["record"] == spec["record"]) & (events["side"] == "device")]
    if selected.empty or selected.event_id.duplicated().any():
        raise ValueError("无对应逐拍记录或事件重复")
    peaks = []
    positions = []
    for block in segments:
        start, end = block["start_row"], block["end_row"]
        rule = AnalysisRule(
            columns={"green": channel},
            sampling={**spec.get("sampling", {}), "timestamp_unit": "ms"},
        )
        windows = analyze_windows(
            raw.iloc[start:end].reset_index(drop=True),
            rule,
            rate,
            axes,
            [channel],
            "",
            clock,
            0,
            0,
            "auto",
        )["signal_windows"]
        for window in windows:
            wave = window["channels"][channel]
            if wave["status"] != "observation":
                continue
            for index in wave["peak_rows"]:
                peaks.append(times[start + index])
                positions.append((start + index, block, window))
    rows = []
    for event in selected.itertuples():
        time = decimal_value(event.anchor_ms)
        row = dict(
            test_id=test_id,
            event_id=event.event_id,
            anchor_ms=event.anchor_ms,
            reason=event.reason,
            status="unmatched",
            peak_row=None,
        )
        rows.append(row)
        if time is None or not event.pair_id:
            row["status"] = "insufficient"
            continue
        anchor = time - delay
        pos = bisect_left(peaks, anchor)
        options = [
            j for j in (pos - 1, pos) if 0 <= j < len(peaks) and abs(peaks[j] - anchor) <= tolerance
        ]
        if len(options) != 1:
            row["status"] = "ambiguous" if options else "unmatched"
            continue
        idx = options[0]
        peak, block, window = positions[idx]
        if not times[block["start_row"]] <= anchor <= times[block["end_row"] - 1]:
            continue
        row.update(
            peak_row=peak,
            peak_ms=str(peaks[idx]),
            delta_ms=str(peaks[idx] - anchor),
            segment_id=block["segment_id"],
            motion=window["state"],
            status="matched",
        )
    counts = Counter(row["peak_row"] for row in rows)
    for row in rows:
        if row["peak_row"] is not None and counts[row["peak_row"]] > 1:
            row["status"] = "ambiguous"
    return rows
