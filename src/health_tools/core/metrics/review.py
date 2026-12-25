"""只读 VSHB 加载、复核和绘图。"""

import csv
import re
from pathlib import Path

import pandas as pd

from health_tools.core.vshb import VSHB_POSITIONAL_COMP_COLUMN, read_vshb_result

from .point import PointPolicy, select_points, summarize


def read_vshb(path: Path, root: Path, export: Path | None = None) -> pd.DataFrame:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = [row for row in csv.reader(stream) if row and any(cell.strip() for cell in row)]
    if not rows:
        raise ValueError("空文件")
    try:
        float(rows[0][0])
    except ValueError:
        positional = False
        header = rows.pop(0)
    else:
        positional = True
        if len(rows[0]) != 33:
            raise ValueError("无表头 VSHB 需要 33 列")
        header = [f"column_{i}" for i in range(33)]
        header[0], header[1], header[2], header[29], header[30] = (
            "second",
            "algo_hr",
            "ref",
            "hw",
            "fw",
        )
    if not rows or any(len(row) != len(header) for row in rows):
        raise ValueError("VSHB 行数或列数异常")
    names = [cell.strip().lower() for cell in header]
    if len(set(names)) != len(names):
        raise ValueError("表头重复")
    data = pd.DataFrame(rows, columns=header)

    def find(*prefixes: str, required: bool = False):
        matches = [i for i, n in enumerate(names) if n.startswith(prefixes)]
        if len(matches) > 1:
            raise ValueError(f"列映射不唯一 {prefixes}")
        if matches:
            return pd.to_numeric(data.iloc[:, matches[0]], errors="coerce")
        if required:
            raise ValueError(f"缺列 {prefixes}")
        return float("nan")

    relative = path.relative_to(root)
    parts = relative.parts[:-1]
    hand = parts[-1] if parts and parts[-1] in {"左手", "右手"} else ""
    people = parts[1:-1] if hand else parts[1:]
    frame = pd.DataFrame(
        {
            "time": pd.to_numeric(data.iloc[:, 0], errors="raise"),
            "value": find("algo", "offline", "hr_off", required=True),
            "ref": find("polar", "ref", "gold"),
            "online": find("fw", "online", "hr_on"),
            "comp": find("hw", "huawei", "comp", "cmp_hr"),
            "scene": parts[0] if parts else "单例",
            "person": re.sub("（.*?）", "", people[-1]) if people else "",
            "hand": hand,
            "test_id": relative.as_posix(),
            "version": "VSHB",
        }
    )
    frame["row_id"] = range(1, len(frame) + 1)
    if positional:
        native = read_vshb_result(path, positional_online_col=30)
        if len(native) != len(frame):
            raise ValueError("VSHB 原生读取行数不一致")
        frame["value"] = native.offline
        frame["ref"] = native.ref
        frame["online"] = native.online
    if export is not None:
        if path.resolve() == export.resolve():
            raise ValueError("禁止覆盖原始 VSHB")
        if positional:
            valid = frame.comp.gt(0) & frame.comp.le(300)
            data[header[VSHB_POSITIONAL_COMP_COLUMN]] = frame.comp.where(valid)
        elif not any(name in names for name in ("comp", "comp_hr", "cmp_hr")):
            data["Comp"] = frame.comp
        export.parent.mkdir(parents=True, exist_ok=True)
        with export.open("x", encoding="utf-8-sig", newline="") as destination:
            data.to_csv(destination, index=False, header=not positional, na_rep="nan")
    return frame


def review(frame: pd.DataFrame, profiles: list[str], threshold: float, minimum: int):
    keys = ["version", "scene", "person", "hand"]
    frame = frame.copy()
    frame["excluded"] = False
    frame["reason"] = ""
    for identity, group in frame.groupby(keys, dropna=False):
        valid = group.online.gt(0) & group.online.le(300) & group.ref.gt(0) & group.ref.le(300)
        count = valid.sum()
        if not all(identity[2:]):
            reason = "人员或手未知"
        elif count < minimum:
            reason = "在线配对不足"
        elif (group.online[valid] - group.ref[valid]).abs().le(10).sum() * 100 < count * threshold:
            reason = "在线±10达标率低于阈值"
            frame.loc[group.index, "excluded"] = True
        else:
            reason = "保留"
        frame.loc[group.index, "reason"] = reason
    rows = []
    details = []
    for channel in ("value", "online", "comp"):
        data = select_points(frame.assign(value=frame[channel]), PointPolicy(maximum=300))
        data["channel"] = channel
        details.append(data)
        for stage, subset in (("原始", data), ("复审", data[~data.excluded])):
            for dimensions in (keys[:1], keys[:2], keys[:3], keys, keys + ["test_id"]):
                for identity, group in subset.groupby(dimensions, dropna=False):
                    stats = summarize(group, profiles, ())
                    errors = (group.value - group.ref).abs()[group.paired]
                    stats["within_15"] = errors.le(15).mean()
                    stats["ge_30"] = errors.ge(30).mean()
                    refs = group.ref[group.valid_ref]
                    stats["frozen_rate"] = refs.eq(refs.shift()).mean()
                    rows.append(
                        dict(zip(dimensions, identity), stage=stage, channel=channel, **stats)
                    )
    return pd.DataFrame(rows), pd.concat(details, ignore_index=True)


def plot_pairs(frame: pd.DataFrame, destination: Path) -> None:
    from matplotlib import font_manager
    from matplotlib.figure import Figure

    figure = Figure(figsize=(12, 4), layout="constrained")
    scatter, ba, dist = figure.subplots(1, 3)
    pairs = frame[frame.paired]
    if pairs.empty:
        raise ValueError("无有效配对，无法绘图")
    labels = [key for key in ("version", "scene", "channel") if key in pairs]
    for identity, group in pairs.groupby(labels, dropna=False):
        name = "/".join(map(str, identity))
        ref, pred = group.pair_ref, group.selected_value
        delta = pred - ref
        scatter.scatter(ref, pred, label=name, s=10)
        ba.scatter((pred + ref) / 2, delta, s=10)
        ba.axhline(delta.mean(), linewidth=1)
        if len(delta) > 1:
            for sign in (-1, 1):
                ba.axhline(delta.mean() + sign * 1.96 * delta.std(), linestyle=":", linewidth=1)
        dist.hist(delta, bins="auto", histtype="step")
    scatter.set(xlabel="Reference", ylabel="Output")
    available = {font.name for font in font_manager.fontManager.ttflist}
    fonts = [
        name for name in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC") if name in available
    ]
    scatter.legend(prop={"family": fonts or ["DejaVu Sans"]})
    ba.set(xlabel="Pair mean", ylabel="Output - reference")
    dist.set(xlabel="Error", ylabel="Count")
    figure.savefig(destination)
