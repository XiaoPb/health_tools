"""增强统计与点测复核。"""

from pathlib import Path

import click

from health_tools.api import GHealthError, MetricsRequest, run_metrics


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
def metrics_cmd(**options):
    """增强统计分析。"""
    try:
        result = run_metrics(MetricsRequest(**options))
    except GHealthError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"输出 {result.output}，输入行数 {result.rows}，配对数 {result.pairs}")
    if result.errors:
        raise click.ClickException("\n".join(result.errors))
