"""metrics 命令：增强统计"""

import json
from datetime import datetime
from pathlib import Path

import click
import pandas as pd

from health_tools.core.metrics import (
    compute_profile,
    create_out_by_filter,
    create_snr_filter,
    get_registry,
    save_metrics_xlsx,
)


@click.command(name="metrics")
@click.option("--root", type=click.Path(exists=True), required=True, help="数据根目录")
@click.option("--profiles", default="basic", help="指标组合（逗号分隔）")
@click.option("--group-by", default="version", help="分组列名")
@click.option("--filter-out-by", type=float, help="误差过滤阈值")
@click.option("--filter-snr", type=float, help="SNR 过滤阈值")
@click.option("--out", type=click.Path(), required=True, help="输出 Excel 文件")
def metrics_cmd(
    root: str,
    profiles: str,
    group_by: str,
    filter_out_by: float,
    filter_snr: float,
    out: str,
):
    """增强统计分析"""
    root_path = Path(root)
    out_path = Path(out)

    click.echo(f"加载数据: {root_path}")

    # 查找数据文件
    data_files = list(root_path.glob("**/merged_results.csv"))
    if not data_files:
        click.secho("错误: 未找到 merged_results.csv", fg="red")
        return

    df = pd.read_csv(data_files[0])
    click.echo(f"  样本数: {len(df)}")

    # 构建过滤器
    filters = []
    if filter_out_by:
        filters.append(create_out_by_filter(filter_out_by))
        click.echo(f"  过滤: 误差 > {filter_out_by}")

    if filter_snr:
        filters.append(create_snr_filter(filter_snr))
        click.echo(f"  过滤: SNR < {filter_snr}")

    # 计算指标
    profile_list = [p.strip() for p in profiles.split(",")]
    click.echo(f"\n计算指标组合: {profile_list}")

    all_results = {
        "timestamp": datetime.now().isoformat(),
        "dataset": str(root_path),
        "groups": {},
    }

    for profile_name in profile_list:
        click.echo(f"\n  组合: {profile_name}")
        try:
            results = compute_profile(
                df, profile_name, filters=filters if filters else None, group_by=group_by
            )

            # 合并结果
            for group_name, metrics in results.items():
                if group_name not in all_results["groups"]:
                    all_results["groups"][group_name] = {}
                all_results["groups"][group_name].update(metrics)

            click.echo(f"    ✓ 完成")
        except ValueError as e:
            click.secho(f"    ✗ 错误: {e}", fg="red")

    # 保存结果
    click.echo(f"\n保存结果: {out_path}")
    save_metrics_xlsx(all_results, out_path)

    click.secho(f"\n✓ 增强统计完成！", fg="green")
    click.echo(f"  输出: {out_path}")
