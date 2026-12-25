"""增强统计与点测复核。"""

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from health_tools.core.metrics.point import PointPolicy, select_points, summarize
from health_tools.core.metrics.registry import get_registry
from health_tools.core.metrics.review import plot_pairs, read_vshb, review
from health_tools.core.metrics.spo2 import apply_union_denominators, discover_results, read_result

from .errors import OperationError, RequestValidationError


def load_table(path: Path, source: str, group: str, snr: float | None) -> pd.DataFrame:
    data = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    if data.empty:
        raise ValueError("空表")
    for column in ("version", "value", group):
        if column not in data or (column != "value" and data[column].eq("").any()):
            raise ValueError(f"缺列或空值 {column}")
    if snr is not None and "snr" not in data:
        raise ValueError("缺列 snr")
    if "ref" not in data:
        data["ref"] = float("nan")
    if "test_id" not in data:
        data["test_id"] = [f"{source}:{i}" for i in range(len(data))]
    if "row_id" not in data:
        data["row_id"] = range(1, len(data) + 1)
    if "time" not in data:
        data["time"] = data.groupby(["version", "test_id"]).cumcount()
    for column in ("value", "ref", "time", "snr"):
        if column in data:
            data[column] = pd.to_numeric(data[column], errors="coerce")
    if data.test_id.eq("").any() or data.row_id.eq("").any() or data.time.isna().any():
        raise ValueError("测试标识、行号或时间无效")
    return data


def aggregate(frame: pd.DataFrame, group: str, profiles: list[str], low: tuple[float, ...]):
    rows = []
    for dimension in dict.fromkeys(
        [group, "version", "test_id", "person", "hand", "scene", "skin", "time", "ref_bin"]
    ):
        if dimension not in frame:
            continue
        keys = ["version"] if dimension == "version" else ["version", dimension]
        for identity, subset in frame.groupby(keys, dropna=False, observed=True):
            rows.append(
                dict(zip(keys, identity), dimension=dimension, **summarize(subset, profiles, low))
            )
    return pd.DataFrame(rows)


def compare_versions(frame: pd.DataFrame) -> pd.DataFrame:
    """按测试并集对齐，区分缺文件和已有测试未出值。"""
    grouped = frame.groupby(["test_id", "version"], sort=False)
    counts = grouped[["output", "paired"]].sum()
    counts["rows"] = grouped.size()
    counts["mean"] = (
        frame.selected_value.where(frame.output).groupby([frame.test_id, frame.version]).mean()
    )
    comparison = pd.DataFrame(counts.unstack("version"))
    comparison.columns = [f"{key[1]}_{key[0]}" for key in comparison.columns]
    return comparison.reset_index()


@dataclass(frozen=True)
class MetricsRequest:
    root: Path
    out: Path
    profiles: str = "basic"
    group_by: str = "version"
    filter_out_by: float | None = None
    filter_snr: float | None = None
    select: str | None = None
    after: float = 0
    steady: int = 3
    out_by: float | None = None
    maximum: float = 100
    ref_policy: str | None = None
    spo2_results: bool = False
    vshb: bool = False
    hand_threshold: float = 70
    hand_min: int = 30
    plot: Path | None = None
    comp_dir: Path | None = None


@dataclass(frozen=True)
class MetricsResult:
    output: Path
    rows: int
    pairs: int
    errors: tuple[str, ...]


def run_metrics(request: MetricsRequest) -> MetricsResult:
    """生成统计报表并返回批次状态。"""
    try:
        return _run_metrics(request)
    except (ValueError, OSError, UnicodeError, pd.errors.ParserError) as exc:
        raise OperationError(str(exc)) from exc


def _run_metrics(request: MetricsRequest) -> MetricsResult:
    root = request.root
    group_by = request.group_by
    filter_out_by = request.filter_out_by
    filter_snr = request.filter_snr
    out = request.out
    select = request.select
    after = request.after
    steady = request.steady
    out_by = request.out_by
    maximum = request.maximum
    ref_policy = request.ref_policy
    spo2_results = request.spo2_results
    vshb = request.vshb
    hand_threshold = request.hand_threshold
    hand_min = request.hand_min
    plot = request.plot
    comp_dir = request.comp_dir
    if spo2_results and (vshb or filter_snr is not None):
        raise RequestValidationError("血氧结果目录不能同时使用 VSHB 或 SNR 过滤")
    select = select or ("last" if spo2_results else "all")
    ref_policy = ref_policy or ("auto" if spo2_results else "row")
    profiles = [name.strip() for name in request.profiles.split(",")]
    for name in profiles:
        if name not in get_registry().list_profiles():
            raise RequestValidationError(f"未知指标组合 {name}")
    if out.suffix.lower() != ".xlsx":
        raise RequestValidationError("输出需为 xlsx")
    if vshb and (
        select != "all"
        or out_by is not None
        or filter_out_by is not None
        or filter_snr is not None
        or ref_policy != "row"
    ):
        raise RequestValidationError("VSHB 复核仅支持逐行原始配对")
    if comp_dir and not vshb:
        raise RequestValidationError("Comp 导出需要 --vshb")
    if plot and (plot.resolve() == out.resolve() or plot.suffix.lower() not in {".png", ".pdf"}):
        raise RequestValidationError("图需为独立 PNG 或 PDF")
    versions = discover_results(root) if spo2_results else {}
    if spo2_results:
        paths = list(versions)
    elif root.is_file():
        paths = [root]
    elif vshb:
        paths = sorted([*root.rglob("*.vshb"), *root.rglob("*.csv")])
    else:
        paths = sorted(root.rglob("merged_results.csv"))
    base = root.parent if root.is_file() else root
    if comp_dir:
        if comp_dir.resolve() == base.resolve():
            raise RequestValidationError("副本目录必须独立")
        if comp_dir.resolve().is_relative_to(base.resolve()):
            paths = [
                path for path in paths if not path.resolve().is_relative_to(comp_dir.resolve())
            ]
    if not paths:
        raise RequestValidationError("未找到输入表")
    frames = []
    sources = []
    seen = set()
    errors: list[str] = []
    for path in paths:
        source = path.relative_to(base).as_posix()
        info = dict(source=source, rows=0, status="完成", reason="")
        sources.append(info)
        try:
            if path.resolve() in seen:
                info["status"] = "重复路径"
                continue
            seen.add(path.resolve())
            if vshb:
                table = read_vshb(path, base, comp_dir / source if comp_dir else None)
            elif spo2_results:
                table = read_result(path, versions[path])
                if group_by not in table:
                    raise ValueError(f"缺分组列 {group_by}")
            else:
                table = load_table(path, source, group_by, filter_snr)
            info["rows"] = len(table)
            table["source"] = source
            frames.append(table)
        except (ValueError, OSError, UnicodeError, pd.errors.ParserError) as exc:
            errors.append(f"{source} {exc}")
            info.update(status="失败", reason=str(exc))

    if not frames:
        raise RequestValidationError("没有可用输入")
    frame = pd.concat(frames, ignore_index=True)
    keys = ["version", "test_id", "row_id"]
    duplicates = frame.duplicated(keys, keep=False)
    if duplicates.any():
        repeated = frame[duplicates]
        if repeated.drop(columns="source").drop_duplicates().duplicated(keys).any():
            raise RequestValidationError("同版本测试行内容冲突")
        discarded = frame.duplicated(keys)
        for info in sources:
            info["duplicates"] = int((discarded & frame.source.eq(str(info["source"]))).sum())
        frame = frame[~discarded]
    if vshb:
        summary, details = review(frame, profiles, hand_threshold, hand_min)
        original = summary[summary.stage == "原始"]
    else:
        try:
            details = select_points(
                frame,
                PointPolicy(select, after, steady, out_by, maximum=maximum, ref_policy=ref_policy),
            )
        except ValueError as exc:
            raise RequestValidationError(str(exc)) from exc
        details["ref_bin"] = pd.cut(
            details.pair_ref,
            [0, 85, 90, 95, maximum] if maximum > 95 else [0, maximum],
            right=False,
        ).astype(str)
        details.loc[details.pair_ref.eq(maximum), "ref_bin"] = f"{maximum:g}"
        original = aggregate(details, group_by, profiles, (95, 90, 85))
        details["filtered"] = False
        if filter_out_by is not None:
            details["filtered"] |= (
                ~(details.selected_value - details.pair_ref).abs().le(filter_out_by)
            )
        if filter_snr is not None:
            details["filtered"] |= ~details.snr.ge(filter_snr)
        details.loc[details.filtered, ["output", "paired"]] = False
        details["missing"] = ~details.groupby(["version", "test_id"]).output.transform("any")
        summary = aggregate(details, group_by, profiles, (95, 90, 85))
        if spo2_results:
            apply_union_denominators(original, details)
            apply_union_denominators(summary, details)
    if plot and details.paired.any():
        plot.parent.mkdir(parents=True, exist_ok=True)
        plot_pairs(details, plot)
    out.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        sheets = [
            ("概览", summary),
            ("原始", original),
            ("来源", pd.DataFrame(sources)),
            ("明细", details),
        ]
        if not vshb:
            sheets.append(("版本对照", compare_versions(details)))
        for name, data in sheets:
            data.to_excel(writer, sheet_name=name, index=False, freeze_panes=(1, 0))
            sheet = writer.sheets[name]
            sheet.auto_filter.ref = sheet.dimensions
            for row in sheet.iter_rows():
                for cell in row:
                    if cell.data_type == "f":
                        cell.data_type = "s"
    if not details.paired.any():
        errors.append("零有效配对，已保留出值统计")
    return MetricsResult(out, len(frame), int(details.paired.sum()), tuple(errors))
