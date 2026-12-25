"""按协议枚举期望键，保留两侧全部观测，独立于金标。"""

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, localcontext

UNITS = {"hr": "bpm", "spo2": "百分点", "ppi": "ms", "rri": "ms"}


def decimal_value(raw):
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        return None
    if not value.is_finite() or abs(value.adjusted()) > 1000:
        return None
    return value


def comparison_parameters(metric, *, delay=0, delay_source=None, unit=None, tolerance=None):
    known = UNITS.get(metric.lower())
    if known and unit and unit != known:
        raise ValueError("指标单位不符")
    limit = decimal_value(tolerance if tolerance is not None else 1)
    if not known and (not unit or tolerance is None):
        raise ValueError("未知指标须指定单位和容差")
    if limit is None or limit < 0 or (known and limit != 1):
        raise ValueError("复现容差无效")
    shift = decimal_value(delay)
    if shift is None or (shift and not delay_source):
        raise ValueError("固定延迟缺少依据")
    return known or unit, limit, shift


def compare_outputs(
    test_id,
    metric,
    expected,
    online,
    offline,
    *,
    delay=0,
    delay_source=None,
    invalid_codes=(),
    unit=None,
    tolerance=None,
):
    """每条观测为 (协议键, 值, 原始行号)。固定延迟以协议键的单位表示。"""
    label, limit, shift = comparison_parameters(
        metric, delay=delay, delay_source=delay_source, unit=unit, tolerance=tolerance
    )
    keys = [decimal_value(k) for k in expected]
    if None in keys or len(keys) != len(set(keys)):
        raise ValueError("预期键无效或重复")
    wanted = set(keys)
    invalid = {decimal_value(x) for x in invalid_codes}
    by_key = defaultdict(lambda: [[], []])
    with localcontext() as ctx:
        ctx.prec = 4096
        for side, rows in enumerate((online, offline)):
            for key, value, row in rows:
                number = decimal_value(key)
                if number is None:
                    raise ValueError(f"第 {row} 行协议键无效")
                by_key[number - shift if side else number][side].append((key, value, row))
        details = []
        counts = Counter()
        maximum = maximum_key = first = None
        paired = 0
        for key in keys + sorted(set(by_key) - wanted):
            left, right = by_key[key]
            reasons = []
            if key not in wanted:
                reasons.append("extra")
            values = []
            for name, entries in (("online", left), ("offline", right)):
                value = None
                if not entries:
                    reasons.append("missing_" + name)
                elif len(entries) > 1:
                    reasons.append("duplicate_" + name)
                else:
                    value = decimal_value(entries[0][1])
                    if value is None or value in invalid:
                        reasons.append("invalid_" + name)
                values.append(value)
            delta = None
            if not reasons:
                paired += 1
                delta = values[1] - values[0]
                if maximum is None or abs(delta) > maximum:
                    maximum, maximum_key = abs(delta), str(key)
                if abs(delta) > limit:
                    reasons.append("over_limit")
            if reasons and first is None:
                first = str(key)
            counts.update(reasons)
            detail = dict(
                test_id=test_id,
                metric=metric,
                unit=label,
                key=str(key),
                expected=int(key in wanted),
                delta=str(delta) if delta is not None else "",
                delay=str(shift),
                delay_source=delay_source,
                issues="|".join(reasons),
            )
            for name, entries in (("online", left), ("offline", right)):
                for i, suffix in enumerate(("_key", "", "_row")):
                    detail[name + suffix] = "|".join(str(item[i]) for item in entries)
            details.append(detail)
    return (
        dict(
            passed=bool(keys) and not counts and paired == len(keys),
            expected=len(keys),
            paired=paired,
            counts=dict(counts),
            first_issue=first,
            max_key=maximum_key,
            max_abs_diff=str(maximum) if maximum is not None else None,
        ),
        details,
    )
