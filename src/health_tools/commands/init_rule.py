"""init-rule 命令：规则辅助生成"""

import json
from pathlib import Path

import click

from health_tools.rules.generator import (
    apply_answers,
    generate_parse_rule_draft,
    load_answers,
    save_draft,
    scan_raw_files,
)


@click.group(name="init-rule")
def init_rule_cmd():
    """规则辅助生成工具"""
    pass


@init_rule_cmd.command(name="scan")
@click.option("--raw-dir", type=click.Path(exists=True), required=True, help="原始数据目录")
@click.option("--out", type=click.Path(), required=True, help="输出扫描结果文件")
@click.option("--sample-size", type=int, default=5, help="采样文件数")
def scan(raw_dir: str, out: str, sample_size: int):
    """扫描原始数据文件结构"""
    raw_dir_path = Path(raw_dir)
    out_path = Path(out)

    click.echo(f"扫描目录: {raw_dir_path}")
    result = scan_raw_files(raw_dir_path, sample_size)

    click.echo("\n扫描结果:")
    click.echo(f"  文件数: {result['files_scanned']}")
    click.echo(f"  列数: {len(result['columns'])}")
    click.echo("\n列信息:")
    for col in result["columns"][:10]:
        click.echo(f"  - {col['name']} (出现 {col['frequency']} 次)")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    click.secho(f"\n✓ 扫描结果已保存到: {out_path}", fg="green")


@init_rule_cmd.command(name="draft")
@click.option(
    "--scan", "scan_file", type=click.Path(exists=True), required=True, help="扫描结果文件"
)
@click.option("--chip", type=str, required=True, help="芯片型号（如 gh3036）")
@click.option("--out", type=click.Path(), default="draft.yaml", help="输出草稿文件")
def draft(scan_file: str, chip: str, out: str):
    """生成规则草稿"""
    scan_path = Path(scan_file)
    out_path = Path(out)

    with open(scan_path, encoding="utf-8") as f:
        scan_result = json.load(f)

    click.echo("生成规则草稿...")
    draft_data = generate_parse_rule_draft(scan_result, chip)

    save_draft(draft_data, out_path, format="yaml")

    click.secho(f"\n✓ 规则草稿已保存到: {out_path}", fg="green")

    if draft_data.get("questions"):
        click.echo(f"\n需要回答 {len(draft_data['questions'])} 个问题:")
        for q in draft_data["questions"]:
            click.echo(f"  - {q['question']}")
            click.echo(f"    选项: {', '.join(q['options'])}")

        answers_file = out_path.with_suffix(".answers.json")
        click.echo(f"\n请编辑答案文件: {answers_file}")
        click.echo(
            f"然后运行: ghealth_tool init-rule apply --draft {out_path} --answers {answers_file}"
        )

        # 创建空答案模板
        answers_template = {q["column"]: "" for q in draft_data["questions"]}
        with open(answers_file, "w", encoding="utf-8") as f:
            json.dump(answers_template, f, ensure_ascii=False, indent=2)


@init_rule_cmd.command(name="apply")
@click.option("--draft", type=click.Path(exists=True), required=True, help="规则草稿文件")
@click.option("--answers", type=click.Path(exists=True), required=True, help="用户答案文件")
@click.option("--out", type=click.Path(), required=True, help="输出规则文件")
def apply(draft: str, answers: str, out: str):
    """应用用户答案生成最终规则"""
    draft_path = Path(draft)
    answers_path = Path(answers)
    out_path = Path(out)

    import yaml

    with open(draft_path, encoding="utf-8") as f:
        draft_data = yaml.safe_load(f)

    answers_data = load_answers(answers_path)

    click.echo("应用答案...")
    rule = apply_answers(draft_data, answers_data)

    save_draft(rule, out_path, format="yaml")

    click.secho(f"\n✓ 规则文件已生成: {out_path}", fg="green")
    click.echo("\n列映射:")
    for col in rule["columns"]:
        click.echo(f"  - {col['name']} → {col['role']}")
