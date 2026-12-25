"""逐测试点测与配对统计。"""

import math
from dataclasses import dataclass

import pandas as pd

from .engine import compute_profile
from .registry import get_registry


@dataclass(frozen=True)
class PointPolicy:
    strategy: str = "all"
    after: float = 0
    steady: int = 3
    out_by: float | None = None
    minimum: float = 0
    maximum: float = 100
    ref_policy: str = "row"


def select_points(frame: pd.DataFrame, policy: PointPolicy) -> pd.DataFrame:
    """每次测试独立选择。聚合保留第一条有效行的参考和所有参与行。"""
    if policy.strategy not in {
        "first",
        "last",
        "first_out",
        "first_after",
        "all",
        "mean",
        "median",
        "steady",
    }:
        raise ValueError("未知取值策略")
    if policy.steady < 1 or not policy.minimum < policy.maximum:
        raise ValueError("取值范围或连续点数无效")
    if policy.ref_policy not in {"auto", "row", "file_first", "file_last"}:
        raise ValueError("未知参考策略")
    result = frame.reset_index(drop=True)
    if result[["version", "test_id", "row_id", "time"]].isna().any().any():
        raise ValueError("测试标识、行号和时间不能为空")
    if not result.time.map(math.isfinite).all():
        raise ValueError("时间无效")
    if result.duplicated(["version", "test_id", "row_id"]).any():
        raise ValueError("同版本同测试行号重复")
    result["valid"] = result.value.gt(policy.minimum) & result.value.le(policy.maximum)
    result["valid_ref"] = result.ref.gt(0) & result.ref.le(policy.maximum)
    result["pair_ref"] = result.ref.where(result.valid_ref)
    result["selected"] = False
    result["contributor"] = False
    result["selected_value"] = float("nan")
    result["selected_time"] = result.time.astype(float)
    result["gate"] = ""
    result["first_out_time"] = float("nan")
    for _, group in result.groupby(["version", "test_id"], sort=False):
        group = group.sort_values("time", kind="stable")
        valid = group[group.valid]
        refs = group.pair_ref.dropna()
        if policy.ref_policy != "row" and len(refs):
            reference = refs.iloc[-1 if policy.ref_policy == "file_last" else 0]
            result.loc[group.index, "pair_ref"] = (
                group.pair_ref.fillna(reference) if policy.ref_policy == "auto" else reference
            )
        first = valid.time.iloc[0] if len(valid) else float("nan")
        result.loc[group.index, "first_out_time"] = first
        if policy.out_by is not None and not first <= policy.out_by:
            result.loc[group.index, "gate"] = "未按时出值"
        strategy = policy.strategy
        chosen = group
        if strategy == "first":
            chosen = group.iloc[:1]
        elif strategy == "last":
            chosen = group.iloc[-1:]
        elif strategy == "first_out":
            chosen = valid.iloc[:1] if len(valid) else group.iloc[:1]
        elif strategy == "first_after":
            chosen = valid[valid.time >= policy.after].iloc[:1]
        elif strategy == "steady":
            ends = group.valid.rolling(policy.steady).sum().eq(policy.steady)
            chosen = group[ends.shift(1 - policy.steady, fill_value=False)].iloc[:1]
        elif strategy in {"mean", "median"}:
            chosen = valid.iloc[:1]
            result.loc[valid.index, "contributor"] = True
        result.loc[chosen.index, "selected"] = True
        if strategy in {"mean", "median"} and len(valid):
            result.loc[chosen.index, "selected_value"] = (
                valid.value.mean() if strategy == "mean" else valid.value.median()
            )
            result.loc[chosen.index, "selected_time"] = valid.time.mean()
        else:
            result.loc[chosen.index, "selected_value"] = chosen.value.where(chosen.valid)
    result["output"] = result.selected_value.notna() & result.gate.eq("")
    result["paired"] = result.output & result.pair_ref.notna()
    result["missing"] = ~result.groupby(["version", "test_id"]).output.transform("any")
    return result


def summarize(group: pd.DataFrame, profiles: list[str], low: tuple[float, ...]) -> dict:
    tests = group.groupby(["version", "test_id"])
    total = tests.ngroups
    outputs = tests.output.any().sum()
    pairs = group[group.paired].copy()
    pairs["value"] = pairs.selected_value
    pairs["ref"] = pairs.pair_ref
    values = group.loc[group.output, "selected_value"]
    summary = dict(
        total_tests=total,
        output_tests=outputs,
        paired_tests=tests.paired.any().sum(),
        output_rate=outputs / total,
        raw_rows=len(group),
        selected_rows=group.selected.sum(),
        valid_refs=group.valid_ref.sum(),
        outputs=len(values),
        sample_count=len(pairs),
        mean=values.mean(),
        median=values.median(),
        std=values.std(),
        minimum=values.min(),
        maximum=values.max(),
    )
    for threshold in low:
        count = values.lt(threshold).sum()
        summary[f"lt{threshold:g}"] = count
        summary[f"lt{threshold:g}_of_out"] = count / len(values) if len(values) else None
    if len(pairs):
        for profile in profiles:
            summary.update(compute_profile(pairs, profile))
        summary["within_10"] = (pairs.value - pairs.ref).abs().le(10).mean()
        summary["within_2"] = (pairs.value - pairs.ref).abs().le(2).mean()
        summary["within_5"] = (pairs.value - pairs.ref).abs().le(5).mean()
        summary["bias"] = (pairs.value - pairs.ref).mean()
    else:
        for profile in profiles:
            summary.update(dict.fromkeys(get_registry().get_profile(profile)))
    return summary
