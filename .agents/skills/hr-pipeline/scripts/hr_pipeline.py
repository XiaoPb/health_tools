#!/usr/bin/env python3
"""SPO2 离线跑库分析流水线（简化版）"""

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import click

# 从核心库导入
try:
    from health_tools.utils.config_loader import load_config, validate_config
except ImportError:
    print("错误: 未安装 health_tools，请运行: pip install ghealth-tools>=1.5.0")
    sys.exit(1)


def get_skill_root() -> Path:
    """获取 skill 根目录"""
    return Path(__file__).parent.parent


def load_pipeline_config(user_config: Optional[Path], cli_args) -> Dict[str, Any]:
    """加载流水线配置"""
    skill_root = get_skill_root()
    default_config = skill_root / "configs" / "pipeline_default.yaml"

    config = load_config(
        default_config=default_config, user_config=user_config, cli_args=cli_args
    )

    # 验证必需字段
    validate_config(
        config, ["inputs.raw_dir", "inputs.rule_file", "inputs.tool_root", "outputs.root"]
    )

    return config


def run_convert(config: Dict) -> Path:
    """运行转换步骤"""
    out_root = Path(config["outputs"]["root"])
    converted_dir = out_root / config["outputs"]["structure"]["converted"]
    converted_dir.mkdir(parents=True, exist_ok=True)

    click.echo("步骤 1/4: 转换原始数据...")

    cmd = [
        "ghealth_tool",
        "convert",
        "-i",
        config["inputs"]["raw_dir"],
        "-o",
        str(converted_dir),
        "-r",
        config["inputs"]["rule_file"],
        "-c",
        config["project"]["chip"],
    ]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        click.secho(f"转换失败: {result.stderr}", fg="red")
        if not config["execution"]["continue_on_error"]:
            sys.exit(1)

    return converted_dir


def run_offline(config: Dict, converted_dir: Path) -> Path:
    """运行离线跑库"""
    out_root = Path(config["outputs"]["root"])
    offline_dir = out_root / config["outputs"]["structure"]["offline"]
    offline_dir.mkdir(parents=True, exist_ok=True)

    click.echo("步骤 2/4: 离线算法跑库...")

    # 获取版本列表
    versions = discover_versions(config)
    click.echo(f"  发现 {len(versions)} 个版本")

    for version in versions:
        click.echo(f"  运行版本: {version}")
        cmd = [
            "ghealth_tool",
            "offline",
            "-i",
            str(converted_dir),
            "-o",
            str(offline_dir),
            "--version",
            version,
            "--tool-root",
            config["inputs"]["tool_root"],
        ]

        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            click.secho(f"  版本 {version} 失败: {result.stderr}", fg="red")
            if not config["execution"]["continue_on_error"]:
                sys.exit(1)

    return offline_dir


def run_evaluate(config: Dict, offline_dir: Path) -> Path:
    """运行评估分析"""
    out_root = Path(config["outputs"]["root"])
    reports_dir = out_root / config["outputs"]["structure"]["reports"]
    reports_dir.mkdir(parents=True, exist_ok=True)

    click.echo("步骤 3/4: 评估分析...")

    versions = discover_versions(config)
    versions_str = ",".join(versions)

    cmd = [
        "ghealth_tool",
        "evaluate",
        "--root",
        str(offline_dir),
        "--versions",
        versions_str,
        "--select",
        config["selection"]["strategy"],
        "--report-format",
        config["reports"]["format"],
        "--out",
        str(reports_dir),
    ]

    # 添加选择策略参数
    if config["selection"]["parameters"]:
        for key, value in config["selection"]["parameters"].items():
            cmd.extend([f"--select-{key}", str(value)])

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        click.secho(f"评估失败: {result.stderr}", fg="red")
        if not config["execution"]["continue_on_error"]:
            sys.exit(1)

    return reports_dir


def run_enhanced_metrics(config: Dict, offline_dir: Path, reports_dir: Path):
    """运行增强统计（可选）"""
    if not config["enhanced_metrics"]["enabled"]:
        return

    click.echo("步骤 4/4: 增强统计...")

    profiles_str = ",".join(config["enhanced_metrics"]["profiles"])
    metrics_out = reports_dir / "enhanced_metrics.xlsx"

    cmd = [
        "ghealth_tool",
        "metrics",
        "--root",
        str(offline_dir),
        "--profiles",
        profiles_str,
        "--out",
        str(metrics_out),
    ]

    # 添加过滤器
    if config["enhanced_metrics"]["filters"]["out_by"]:
        cmd.extend(["--filter-out-by", str(config["enhanced_metrics"]["filters"]["out_by"])])

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        click.secho(f"增强统计失败: {result.stderr}", fg="red")


def discover_versions(config: Dict) -> List[str]:
    """发现可用版本"""
    # 实际实现应扫描 tool_root
    selected = config["versions"]["selected"]
    if selected:
        return selected
    # 简化版本：返回空列表，实际应扫描目录
    return []


def save_manifest(config: Dict, output_path: Path):
    """保存运行清单"""
    manifest = {
        "created_at": datetime.now().isoformat(),
        "config": config,
        "status": "completed",
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)


@click.command()
@click.option(
    "--config",
    type=click.Path(exists=True),
    help="配置文件路径",
)
@click.option("--rule", type=click.Path(exists=True), help="规则文件（覆盖配置）")
@click.option("--raw-dir", type=click.Path(exists=True), help="原始数据目录（覆盖配置）")
@click.option("--tool-root", type=click.Path(exists=True), help="工具根目录（覆盖配置）")
@click.option("--out", type=click.Path(), help="输出目录（覆盖配置）")
@click.option("--versions", help="版本列表（逗号分隔）")
@click.option("--dry-run", is_flag=True, help="预检模式")
def main(
    config: Optional[str],
    rule: Optional[str],
    raw_dir: Optional[str],
    tool_root: Optional[str],
    out: Optional[str],
    versions: Optional[str],
    dry_run: bool,
):
    """SPO2 离线跑库分析流水线

    使用配置文件或命令行参数指定输入和选项。
    """
    import argparse

    # 构建 CLI args
    args = argparse.Namespace()
    if rule:
        args.inputs = {"rule_file": rule}
    if raw_dir:
        if not hasattr(args, "inputs"):
            args.inputs = {}
        args.inputs["raw_dir"] = raw_dir
    if tool_root:
        if not hasattr(args, "inputs"):
            args.inputs = {}
        args.inputs["tool_root"] = tool_root
    if out:
        args.outputs = {"root": out}
    if versions:
        args.versions = {"selected": versions.split(",")}

    # 加载配置
    config_path = Path(config) if config else None
    pipeline_config = load_pipeline_config(config_path, args if hasattr(args, "inputs") else None)

    click.echo("SPO2 离线跑库分析流水线 v2.0.0")
    click.echo("=" * 50)

    if dry_run:
        click.echo("\n配置预检:")
        click.echo(f"  芯片: {pipeline_config['project']['chip']}")
        click.echo(f"  原始数据: {pipeline_config['inputs']['raw_dir']}")
        click.echo(f"  规则文件: {pipeline_config['inputs']['rule_file']}")
        click.echo(f"  工具根目录: {pipeline_config['inputs']['tool_root']}")
        click.echo(f"  输出目录: {pipeline_config['outputs']['root']}")
        click.echo(f"  选择策略: {pipeline_config['selection']['strategy']}")
        click.secho("\n✓ 配置验证通过", fg="green")
        return

    # 实际运行
    try:
        out_root = Path(pipeline_config["outputs"]["root"])
        out_root.mkdir(parents=True, exist_ok=True)

        # 执行流水线
        converted_dir = run_convert(pipeline_config)
        offline_dir = run_offline(pipeline_config, converted_dir)
        reports_dir = run_evaluate(pipeline_config, offline_dir)
        run_enhanced_metrics(pipeline_config, offline_dir, reports_dir)

        # 保存清单
        manifest_path = out_root / "run_manifest.json"
        save_manifest(pipeline_config, manifest_path)

        click.echo("\n" + "=" * 50)
        click.secho("✓ 流水线完成！", fg="green")
        click.echo(f"\n输出目录: {out_root}")
        click.echo(f"  报告: {reports_dir}")

    except Exception as e:
        click.secho(f"\n✗ 流水线失败: {e}", fg="red")
        sys.exit(1)


if __name__ == "__main__":
    main()
