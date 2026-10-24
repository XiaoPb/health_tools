"""HRV 分析流水线：输入读取 → 分段对齐 → 剔除 → 达标判定 → 报告。"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Sequence

import numpy as np

from .alignment import group_metrics, segment_align
from .artifacts import remove_mismatched
from .charts import (
    plot_aggregate_bars,
    plot_aligned_result,
    plot_segmented_alignment,
)
from .inputs import (
    HrvPairInput,
    discover_hrv_inputs,
    load_pair_sequences,
)
from .models import HrvRecord, HrvRule, HrvSummary
from .report_md import write_hrv_markdown
from .report_ppt import generate_hrv_report
from .report_xlsx import export_hrv_xlsx

ProgressCallback = Callable[[str, int, int], None]


@dataclass
class HrvRunResult:
    summary: HrvSummary
    summary_path: Path
    csv_path: Path
    xlsx_path: Optional[Path] = None
    ppt_path: Optional[Path] = None
    markdown_path: Optional[Path] = None
    figure_paths: List[Path] = field(default_factory=list)


def process_pair(
    name: str,
    category: str,
    device: Sequence[float],
    polar: Sequence[float],
    rule: HrvRule,
    *,
    device_source: str = "",
    polar_source: str = "",
    warnings: Optional[Sequence[str]] = None,
) -> HrvRecord:
    """处理一条 Device/Polar 配对，返回对齐与达标结果。"""
    result = segment_align(
        device,
        polar,
        segment_beats=rule.alignment.segment_beats,
        lam=rule.alignment.continuity_penalty,
        clean=rule.alignment.clean,
        trim=rule.alignment.trim,
        mae_bad=rule.alignment.mae_bad_ms,
        lag_range=rule.alignment.lag_range,
    )
    aligned_device = np.asarray(result["device_aligned"], dtype=float)
    aligned_polar = np.asarray(result["polar_aligned"], dtype=float)
    if len(aligned_device) == 0 or len(aligned_polar) == 0:
        raise ValueError(f"{name} 分段对齐后没有有效数据")
    before = group_metrics(aligned_device, aligned_polar)
    removed = remove_mismatched(
        aligned_device,
        aligned_polar,
        remove=rule.artifacts.enabled,
        res_thr_ms=rule.artifacts.residual_ms,
        use_residual=rule.artifacts.use_residual,
        use_missed=rule.artifacts.use_missed,
        use_extra=rule.artifacts.use_extra,
        use_ectopic=rule.artifacts.use_ectopic,
    )
    after = group_metrics(removed["dev2"], removed["pol2"])
    record = HrvRecord(
        name=name,
        category=category,
        device_source=device_source,
        polar_source=polar_source,
        n=before["n"],
        n_art=removed["n_art"],
        mae0=before["mae"],
        mae1=after["mae"],
        rmd0=before["rmd"],
        rmp0=before["rmp"],
        rmd1=after["rmd"],
        rmp1=after["rmp"],
        dR0=before["dR"],
        dR1=after["dR"],
        trimmed=int(result["trimmed"]),
        n_segments=len(result["segs"]),
        warnings=list(warnings or []),
        align=result,
        aligned_device=aligned_device,
        aligned_polar=aligned_polar,
        final_device=removed["dev2"],
        final_polar=removed["pol2"],
        mask=removed["mask"],
        kinds=removed["kinds"],
    )
    record.criterion_pass = {
        criterion.label: criterion.passed(record) for criterion in rule.criteria
    }
    record.overall_pass = all(record.criterion_pass.values())
    return record


def run_hrv_analysis(
    source: Path,
    rule: HrvRule,
    output: Path,
    *,
    chip_name: Optional[str] = None,
    report: str = "all",
    progress: Optional[ProgressCallback] = None,
    rule_file: str = "",
) -> HrvRunResult:
    """执行完整 HRV 分析并写出 CSV/JSON/xlsx/PPT。"""
    source = Path(source)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    inputs = discover_hrv_inputs(source, rule.inputs)
    records: List[HrvRecord] = []
    skipped: List[dict] = []
    total = len(inputs)
    for index, item in enumerate(inputs, start=1):
        if progress:
            progress(f"分析 {item.name}", index - 1, total)
        try:
            device, polar, warnings = load_pair_sequences(item, chip_name=chip_name)
            record = process_pair(
                item.name,
                item.category,
                device,
                polar,
                rule,
                device_source=item.device_label,
                polar_source=item.polar_label,
                warnings=warnings,
            )
            records.append(record)
        except Exception as exc:  # 单条记录失败不阻断其余记录
            skipped.append({"name": item.name, "reason": str(exc)})
        if progress:
            progress(f"完成 {item.name}", index, total)
    if not records:
        reasons = "；".join(f"{item['name']}: {item['reason']}" for item in skipped[:5])
        raise ValueError(f"没有可分析的 HRV 记录。{reasons}")

    summary = HrvSummary(
        records=records,
        criteria=list(rule.criteria),
        skipped=skipped,
        source=str(source),
        description=rule.description,
    )
    figure_paths: List[Path] = []
    if rule.reports.charts:
        figure_paths.extend(_write_charts(summary, output, rule))
    summary_path = output / "hrv_summary.json"
    summary_path.write_text(
        json.dumps(summary.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    csv_path = output / "hrv_summary.csv"
    _write_summary_csv(summary, csv_path)
    xlsx_path: Optional[Path] = None
    ppt_path: Optional[Path] = None
    markdown_path: Optional[Path] = None
    if rule.reports.xlsx:
        xlsx_path = export_hrv_xlsx(summary, output / "hrv_result.xlsx")
    if report in {"pptx", "all"} and rule.reports.ppt:
        template = _resolve_template(rule, rule_file)
        ppt_path = generate_hrv_report(
            summary,
            output / "analysis_report.pptx",
            template_path=template,
            segment_beats=rule.alignment.segment_beats,
            residual_ms=rule.artifacts.residual_ms,
        )
    if report in {"markdown", "all"}:
        markdown_path = write_hrv_markdown(
            summary, output / "analysis_report.md", segment_beats=rule.alignment.segment_beats
        )
    return HrvRunResult(
        summary=summary,
        summary_path=summary_path,
        csv_path=csv_path,
        xlsx_path=xlsx_path,
        ppt_path=ppt_path,
        markdown_path=markdown_path,
        figure_paths=figure_paths,
    )


def _write_charts(summary: HrvSummary, output: Path, rule: HrvRule) -> List[Path]:
    figure_root = output / "figures" / "hrv"
    paths: List[Path] = []
    for record in summary.records:
        try:
            alignment = plot_segmented_alignment(
                record,
                figure_root / "segmented_alignment",
                segment_beats=rule.alignment.segment_beats,
            )
            if alignment:
                paths.append(alignment)
            paths.extend(
                plot_aligned_result(
                    record,
                    figure_root / "after_removal_clean",
                    marked=False,
                    clean=True,
                )
            )
            paths.extend(
                plot_aligned_result(
                    record,
                    figure_root / "after_removal_marked",
                    marked=True,
                    clean=False,
                )
            )
        except Exception as exc:
            record.warnings.append(f"绘图失败: {exc}")
    try:
        aggregate = plot_aggregate_bars(
            summary.records,
            figure_root / "aggregate" / "aggregate_by_file.png",
            summary.criteria,
            segment_beats=rule.alignment.segment_beats,
        )
        paths.append(aggregate)
    except Exception as exc:
        summary.skipped.append({"name": "aggregate", "reason": f"汇总图生成失败: {exc}"})
    return paths


def _write_summary_csv(summary: HrvSummary, path: Path) -> Path:
    headers = [
        "文件",
        "分类",
        "对齐拍数",
        "剔除点数",
        "MAE(ms)",
        "RMSSD_device",
        "RMSSD_polar",
        "|RMSSD差|(ms)",
        *[criterion.label for criterion in summary.criteria],
        "综合",
        "设备来源",
        "Polar来源",
        "警告",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for record in summary.records:
            writer.writerow(
                [
                    record.name,
                    record.category,
                    record.n,
                    record.n_art,
                    f"{record.mae1:.2f}",
                    f"{record.rmd1:.2f}",
                    f"{record.rmp1:.2f}",
                    f"{record.dR1:.2f}",
                    *[
                        "PASS" if record.criterion_pass.get(criterion.label) else "FAIL"
                        for criterion in summary.criteria
                    ],
                    "PASS" if record.overall_pass else "FAIL",
                    record.device_source,
                    record.polar_source,
                    "；".join(record.warnings),
                ]
            )
    return path


def _resolve_template(rule: HrvRule, rule_file: str) -> Optional[Path]:
    if not rule.reports.ppt_template:
        return None
    template = Path(rule.reports.ppt_template)
    if not template.is_absolute() and rule_file:
        template = Path(rule_file).parent / template
    return template


def load_inputs_preview(source: Path, rule: HrvRule) -> List[HrvPairInput]:
    """只发现输入、不读取序列，便于 CLI 预检和测试。"""
    return discover_hrv_inputs(source, rule.inputs)
