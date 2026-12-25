"""SpO2 结果、信号与标定统计使用同一组数据。"""

import re

import numpy as np
import pandas as pd
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from health_tools.api.errors import RequestValidationError
from health_tools.api.models import ItemResult, ItemStatus, OfflineRequest, OfflineResult
from health_tools.api.operations import _batch


def _curve(path, branch):
    if branch not in ("a", "b"):
        raise ValueError("未知标定分支")
    if path is None:
        return None
    config = path.read_text(encoding="utf-8-sig")
    values = re.findall(r"\.cali_coef_([ab][012])\s*=\s*(-?\d+)\s*,", config)
    if len(dict(values)) != len(values):
        raise ValueError("标定系数重复")
    terms = dict(values)
    keys = [branch + index for index in "210"]
    if not all(key in terms for key in keys):
        return None
    curve = tuple(int(terms[key]) / 10000 for key in keys)
    return curve if any(curve) else None


def _signal(result, signal, folder):
    fig = Figure(figsize=(12, 8), layout="constrained")
    FigureCanvasAgg(fig)
    top, middle, bottom = fig.subplots(3, 1)
    for name in ("refSpO2", "fwSpO2", "fus_spo2"):
        if name in result:
            top.plot(
                result["time"],
                result[name].where(result[name].between(0, 100, inclusive="right")),
                label=name,
            )
    top.legend()
    top.set_xlabel("time")
    if "fus_rvalue" in result:
        top.twinx().plot(result["time"], result.fus_rvalue, color="gray", label="fus_rvalue")
    for name, color in (("ac_pi_red", "red"), ("ac_pi_ir", "blue")):
        middle.plot(signal.frameId, signal[name], label=name, color=color)
    for name in ("accx", "accy", "accz"):
        bottom.plot(signal.frameId, signal[name], label=name)
    for axis in (middle, bottom):
        axis.legend()
        axis.set_xlabel("frameId")
    path = folder / "signal.png"
    fig.savefig(path)
    return path


def _levels(frame, curve, origin):
    rows, samples = [], {}
    for route, ratio in (("net", "chl0_netrvalue"), ("td", "chl0_tdrvalue")):
        if ratio not in frame:
            continue
        valid = (
            frame[ratio].gt(0)
            & np.isfinite(frame[ratio])
            & frame.refSpO2.between(0, 100, inclusive="right")
        )
        for level, group in frame[valid].groupby(frame.refSpO2.round()):
            values = group[ratio]
            predicted = pd.Series(np.nan, index=group.index)
            source = "不可用"
            if route == "net" and "chl0_netspo2" in group:
                predicted = group.chl0_netspo2
                source = "chl0_netspo2"
            elif route == "td" and curve is not None:
                predicted = pd.Series(np.polyval(curve, values), index=group.index)
                source = origin
            errors = (
                predicted.where(predicted.between(0, 100, inclusive="right")) - group.refSpO2
            ).dropna()
            center = values.median()
            row = {
                "route": route,
                "level": int(level),
                "ratio_count": len(values),
                "error_count": len(errors),
                "source": source,
                "center": center,
                "std": values.std(ddof=0),
                "p10": values.quantile(0.1),
                "p90": values.quantile(0.9),
                "mae": errors.abs().mean(),
            }
            for limit in (3, 6, 9):
                row[f"hit_{limit}"] = errors.abs().le(limit).mean()
            for limit in (0.1, 0.2, 0.3):
                row[f"within_{limit}"] = (values - center).abs().le(limit).mean()
            rows.append(row)
            samples[(route, int(level))] = (values, group.refSpO2, errors)
    if not rows:
        raise ValueError("无有效 ratio 和参考值配对")
    return pd.DataFrame(rows), samples


def _calibration(frame, folder, curve, origin):
    table, samples = _levels(frame, curve, origin)
    csv_path = folder / "levels.csv"
    table.to_csv(csv_path, index=False, encoding="utf-8-sig")
    fig = Figure(figsize=(14, 11), layout="constrained")
    FigureCanvasAgg(fig)
    axes = fig.subplots(3, 2).flatten()
    for axis, title in zip(
        axes, ("Ratio / Ref", "Error", "Accuracy", "Count", "Discreteness", "Histogram")
    ):
        axis.set_title(title)
    for route, levels in table.groupby("route"):
        peak = levels.loc[levels.ratio_count.idxmax(), "level"]
        for level in levels.level:
            values, refs, errors = samples[(route, level)]
            axes[0].scatter(
                values,
                refs,
                s=6,
                alpha=0.35,
                label=route if level == levels.level.iloc[0] else None,
            )
            if not errors.empty:
                axes[1].boxplot(
                    errors,
                    positions=[level + (-0.2 if route == "net" else 0.2)],
                    widths=0.3,
                    manage_ticks=False,
                    patch_artist=True,
                    boxprops={"facecolor": "tab:blue" if route == "net" else "tab:orange"},
                )
            if level == peak:
                axes[5].hist(values, alpha=0.5, label=f"{route} {level}")
        for limit in (3, 6, 9):
            axes[2].plot(levels.level, levels[f"hit_{limit}"], label=f"{route} ±{limit}")
        axes[3].plot(levels.level, levels.ratio_count, label=route)
        for limit in (0.1, 0.2, 0.3):
            axes[4].plot(levels.level, levels[f"within_{limit}"], label=f"{route} ±{limit}")
    if curve is not None:
        ratios = pd.concat([values for values, _, _ in samples.values()])
        x = np.linspace(ratios.min(), ratios.max(), 100)
        axes[0].plot(x, np.polyval(curve, x), label="calibration")
    for axis in axes:
        if axis.get_legend_handles_labels()[0]:
            axis.legend()
    chart = folder / "calibration.png"
    fig.savefig(chart)
    return [csv_path, chart]


def run_charts(request: OfflineRequest):
    source, output = request.input_path, request.output_path
    if not source or not source.is_file() or not output or output.exists():
        raise RequestValidationError("需要单个结果 CSV 和新输出目录")
    try:
        frame = pd.read_csv(source)
        if frame.empty:
            raise ValueError("无数据")
        bins = request.exposure_bins
        if bins and (len(bins) < 2 or not np.isfinite(bins).all() or not np.all(np.diff(bins) > 0)):
            raise ValueError("曝光边界必须严格递增")
        groups = []
        if request.skin_column:
            groups.append(request.skin_column)
        if bins:
            frame["exposure_bin"] = pd.cut(
                frame[request.exposure_column], bins, include_lowest=True
            )
            if frame.exposure_bin.isna().any():
                raise ValueError("曝光值未被分箱覆盖")
            groups.append("exposure_bin")
        if groups and frame[groups].isna().any().any():
            raise ValueError("分组字段缺失")
        curve = _curve(request.calibration, request.curve_branch)
        if request.curve_branch == "b" and not request.confirm_branch:
            curve = None
        origin = f"{request.calibration}#{request.curve_branch}"
        output.mkdir(parents=True, exist_ok=False)
        artifacts = []
        if request.signal_path:
            artifacts.append(_signal(frame, pd.read_csv(request.signal_path), output))
        buckets = frame.groupby(groups, observed=True) if groups else [("all", frame)]
        records = []
        for index, (group, part) in enumerate(buckets):
            folder = output / str(index)
            folder.mkdir()
            artifacts.extend(_calibration(part, folder, curve, origin))
            records.append(
                {
                    "folder": index,
                    "group": str(group),
                    "rows": len(part),
                    "curve": origin if curve else "不可用",
                    "coefficients": str(curve),
                }
            )
        summary = output / "groups.csv"
        pd.DataFrame(records).to_csv(summary, index=False, encoding="utf-8-sig")
        artifacts.append(summary)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise RequestValidationError(f"SpO2 图表失败: {exc}") from exc
    return OfflineResult(
        _batch("offline", [ItemResult(ItemStatus.OK, str(source), str(output))], artifacts), output
    )
