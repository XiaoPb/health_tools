"""增强统计与点测复核。"""

from pathlib import Path

import click
import pandas as pd

from health_tools.core.metrics.point import PointPolicy, select_points, summarize
from health_tools.core.metrics.registry import get_registry
from health_tools.core.metrics.review import plot_pairs, read_vshb, review
from health_tools.core.metrics.spo2 import apply_union_denominators, discover_results, read_result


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


@click.command(name="metrics")
@click.option(
    "--root", type=click.Path(exists=True, path_type=Path), required=True, help="数据根目录或单表"
)
@click.option("--profiles", default="basic", help="指标组合（逗号分隔）")
@click.option("--group-by", default="version", help="分组列名")
@click.option("--filter-out-by", "--max-error", type=click.FloatRange(min=0), help="绝对误差上限")
@click.option("--filter-snr", type=float, help="SNR 下限")
@click.option("--out", type=click.Path(path_type=Path), required=True, help="输出 Excel 文件")
@click.option(
    "--select",
    type=click.Choice(
        ["first", "last", "first_out", "first_after", "all", "mean", "median", "steady"]
    ),
    help="默认全行，血氧结果目录默认末行",
)
@click.option("--after", type=float, default=0, help="首个有效出值起始秒")
@click.option("--steady", type=click.IntRange(min=1), default=3, help="连续有效点数")
@click.option("--out-by", type=click.FloatRange(min=0), help="首出值时限（秒）")
@click.option(
    "--maximum", type=click.FloatRange(min=0, min_open=True), default=100, help="有效值上限"
)
@click.option("--ref-policy", type=click.Choice(["row", "auto", "file_first", "file_last"]))
@click.option("--spo2-results", is_flag=True, help="读取多版本 *_result.csv")
@click.option("--vshb", is_flag=True, help="按 VSHB 格式复核")
@click.option(
    "--hand-threshold", type=click.FloatRange(0, 100), default=70, help="手级在线±10达标率下限（%）"
)
@click.option("--hand-min", type=click.IntRange(min=1), default=30, help="手级最少配对数")
@click.option("--plot", type=click.Path(path_type=Path), help="配对图输出路径")
@click.option("--comp-dir", type=click.Path(path_type=Path), help="补齐 Comp 的副本目录")
def metrics_cmd(
    root,
    profiles,
    group_by,
    filter_out_by,
    filter_snr,
    out,
    select,
    after,
    steady,
    out_by,
    maximum,
    ref_policy,
    spo2_results,
    vshb,
    hand_threshold,
    hand_min,
    plot,
    comp_dir,
):
    """增强统计分析。"""
    if spo2_results and (vshb or filter_snr is not None):
        raise click.ClickException("血氧结果目录不能同时使用 VSHB 或 SNR 过滤")
    select = select or ("last" if spo2_results else "all")
    ref_policy = ref_policy or ("auto" if spo2_results else "row")
    profiles = [name.strip() for name in profiles.split(",")]
    for name in profiles:
        if name not in get_registry().list_profiles():
            raise click.ClickException(f"未知指标组合 {name}")
    if out.suffix.lower() != ".xlsx":
        raise click.ClickException("输出需为 xlsx")
    if vshb and (
        select != "all"
        or out_by is not None
        or filter_out_by is not None
        or filter_snr is not None
        or ref_policy != "row"
    ):
        raise click.ClickException("VSHB 复核仅支持逐行原始配对")
    if comp_dir and not vshb:
        raise click.ClickException("Comp 导出需要 --vshb")
    if plot and (plot.resolve() == out.resolve() or plot.suffix.lower() not in {".png", ".pdf"}):
        raise click.ClickException("图需为独立 PNG 或 PDF")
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
            raise click.ClickException("副本目录必须独立")
        if comp_dir.resolve().is_relative_to(base.resolve()):
            paths = [
                path for path in paths if not path.resolve().is_relative_to(comp_dir.resolve())
            ]
    if not paths:
        raise click.ClickException("未找到输入表")
    frames = []
    sources = []
    seen = set()
    failed = False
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
            failed = True
            info.update(status="失败", reason=str(exc))
            click.echo(f"{source} {exc}", err=True)
    if not frames:
        raise click.ClickException("没有可用输入")
    frame = pd.concat(frames, ignore_index=True)
    keys = ["version", "test_id", "row_id"]
    duplicates = frame.duplicated(keys, keep=False)
    if duplicates.any():
        repeated = frame[duplicates]
        if repeated.drop(columns="source").drop_duplicates().duplicated(keys).any():
            raise click.ClickException("同版本测试行内容冲突")
        discarded = frame.duplicated(keys)
        for info in sources:
            info["duplicates"] = int((discarded & frame.source.eq(info["source"])).sum())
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
            raise click.ClickException(str(exc)) from exc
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
    click.echo(f"输出 {out}，输入行数 {len(frame)}，配对数 {details.paired.sum()}")
    if not details.paired.any():
        raise click.ClickException("零有效配对，已保留出值统计")
    if failed:
        raise click.ClickException("部分输入失败，见来源页")
