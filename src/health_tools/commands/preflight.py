"""共用检查与分段命令。"""

import json
from pathlib import Path

import click
import pandas as pd

from health_tools.api import run_preflight, sessionize


@click.command("sessionize")
@click.option(
    "-i",
    "--input",
    "source",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
)
@click.option("-o", "--output", type=click.Path(path_type=Path), required=True)
@click.option("--test-id", help="测试标识，默认使用文件名")
@click.option("--frame-column", default="FRAME_ID", show_default=True)
@click.option("--time-column", default="TimeStamp", show_default=True)
@click.option("--reset-column", help="显式重启标志列")
@click.option("--modulus", type=int, help="计数器模数")
@click.option("--step", default=1, help="帧号步长")
@click.option("--max-gap", type=float, help="最大时间间隔，单位与原始时间列相同")
@click.option("--allowed-missing", default=0, help="容许缺帧数，仍保留断点")
@click.option("--skiprows", default=0, help="表头前信息行数")
def sessionize_cmd(source, output, test_id, skiprows, **options):
    """按原始顺序拆分采集区间并输出 JSON。"""
    try:
        frame = pd.read_csv(
            source, skiprows=skiprows, dtype=str, keep_default_na=False, skip_blank_lines=False
        )
        segments = sessionize(frame, test_id or source.stem, **options)
        if not segments:
            raise ValueError("无数据")
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf8") as stream:
            json.dump(segments, stream, ensure_ascii=False, indent=2)
        click.echo(f"共 {segments[-1]['session']} 次测试，{len(segments)} 个连续段")
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@click.command("preflight")
@click.option(
    "-i",
    "--input",
    "contract",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
    help="测试合同 JSON",
)
@click.option("-o", "--output", type=click.Path(path_type=Path), required=True, help="输出目录")
@click.option("--resume", is_flag=True, help="校验输入与产物后复用整批完整结果")
def preflight_cmd(contract, output, resume):
    """逐测试核查输入、金标与可选的同配置复现。"""
    try:
        records = run_preflight(contract, output, resume=resume)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise click.ClickException(str(exc)) from exc
    failed = 0
    for record in records:
        alignment = record.get("alignment", {})
        failed += int(
            record["state"] != "completed"
            or alignment.get("passed") is False
            or record.get("mapping_check", {}).get("passed") is False
        )
        click.echo(
            f"{record['test_id']} {record['metric']} {record['state']} 复现 {alignment.get('passed')}"
        )
    if failed:
        raise click.ClickException(f"{failed} 项未完成或复现不通过，详见 preflight.json")
