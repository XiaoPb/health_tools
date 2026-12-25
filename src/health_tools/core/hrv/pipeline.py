"""HRV 分析流水线：输入读取 → 分段对齐 → 剔除 → 达标判定 → 报告。"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Sequence

import numpy as np

from health_tools.models.rules import HrvRule

from .alignment import group_metrics, segment_align
from .artifacts import detect_artifacts, remove_mismatched
from .charts import (
    plot_aggregate_bars,
    plot_aligned_result,
    plot_segmented_alignment,
)
from .inputs import discover_hrv_inputs, load_pair_sequences
from .models import HrvRecord, HrvSummary
from .report_md import write_hrv_markdown
from .report_ppt import generate_hrv_report
from .report_xlsx import export_hrv_xlsx

ProgressCallback = Callable[[str, int, int], None]


@dataclass
class HrvRunResult:
    summary: HrvSummary
    summary_path: Path
    csv_path: Path
    events_path: Optional[Path] = None
    xlsx_path: Optional[Path] = None
    ppt_path: Optional[Path] = None
    markdown_path: Optional[Path] = None
    figure_paths: List[Path] = field(default_factory=list)


def _trace_events(
    record: HrvRecord,
    device: Sequence[float],
    polar: Sequence[float],
    source_events: Optional[dict],
    prealigned: bool,
) -> None:
    """保留未配对、插值、剔除和保留拍，配对 ID 在同一记录内唯一。"""
    side_events = {}
    record.trace = dict(
        prealigned=prealigned,
        ppg="未提供",
        acc="未提供",
        paired=record.n,
        retained=record.n - record.n_art,
        segments=[],
    )
    for side, values in (("device", device), ("polar", polar)):
        cleaned = record.align[side + "_clean"]
        events = (source_events or {}).get(side)
        if events is None:
            events = [
                dict(row=i + 1, column=side, raw=value, unit="ms", anchor_ms=None, reason="")
                for i, value in enumerate(values)
            ]
        selected = []
        for index, event in enumerate(events):
            event.update(
                record=record.name,
                side=side,
                event_id=index + 1,
                cleaned_ms=None,
                pair_id=None,
                partner_id=None,
                segment=None,
                lag_beats=None,
                delay_ms=None,
                artifact="",
                interval_pattern="",
                retained=False,
            )
            if not event["reason"]:
                position = len(selected)
                event["cleaned_ms"] = cleaned[position]
                event["reason"] = "未配对"
                selected.append(event)
        record.events.extend(events)
        side_events[side] = selected
        record.trace[side] = dict(
            raw=len(events),
            accepted=len(selected),
            interpolated=int(np.sum(np.asarray(values) != cleaned)),
        )
    cursor = 0
    raw_d, raw_p = [], []
    for seg, (d, p, size) in enumerate(record.align["pair_blocks"], 1):
        # 分段识别相邻短间期，避免先将一对短间期各自标成异位。
        pair = (device[d : d + size], polar[p : p + size])
        _, patterns = detect_artifacts(*pair, use_residual=False, use_ectopic=False)
        _, ectopic = detect_artifacts(*pair, use_residual=False, use_extra=False)
        delays = []
        for i in range(size):
            left, right = side_events["device"][d + i], side_events["polar"][p + i]
            raw_d.append(device[d + i])
            raw_p.append(polar[p + i])
            delay = None
            if left["anchor_ms"] is not None and right["anchor_ms"] is not None:
                delay = left["anchor_ms"] - right["anchor_ms"]
                delays.append(delay)
            for event, partner, value in ((left, right, raw_d[-1]), (right, left, raw_p[-1])):
                event.update(
                    pair_id=cursor + 1,
                    partner_id=partner["event_id"],
                    segment=seg,
                    lag_beats=d - p,
                    delay_ms=delay,
                    artifact=record.kinds[cursor],
                    interval_pattern=patterns[i] or ectopic[i],
                    retained=not bool(record.mask[cursor]),
                    reason="局部基线替换" if event["cleaned_ms"] != value else "",
                )
            cursor += 1
        record.trace["segments"].append(
            dict(
                segment=seg,
                device_start=d + 1,
                polar_start=p + 1,
                count=size,
                lag_beats=d - p,
                delay_ms=float(np.median(delays)) if delays else None,
                delay_change_ms=delays[-1] - delays[0] if len(delays) > 1 else None,
                anchor_pairs=len(delays),
                raw_metrics=group_metrics(raw_d[-size:], raw_p[-size:]),
                cleaned_metrics=group_metrics(
                    record.aligned_device[cursor - size : cursor],
                    record.aligned_polar[cursor - size : cursor],
                ),
            )
        )
    record.trace["before_cleaning"] = group_metrics(raw_d, raw_p)
    for side, events in side_events.items():
        record.trace[side]["unpaired"] = sum(event["pair_id"] is None for event in events)
        record.trace[side]["rejected"] = record.trace[side]["raw"] - len(events)
    record.trace["delay_status"] = "证据不足"
    delays = [event["delay_ms"] for event in side_events["device"] if event["delay_ms"] is not None]
    if len(delays) > 1:
        record.trace["delay_status"] = "固定时延" if np.ptp(delays) <= 1 else "时延变化"
        record.trace["delay_range_ms"] = [min(delays), max(delays)]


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
    prealigned: bool = False,
    source_events: Optional[dict] = None,
) -> HrvRecord:
    """处理一条 Device/Polar 配对，返回对齐与达标结果。"""
    if prealigned:
        if len(device) != len(polar):
            raise ValueError("预对齐输入两侧拍数不同")
        step = rule.alignment.segment_beats
        blocks = [
            (start, start, min(step, len(device) - start)) for start in range(0, len(device), step)
        ]
        result = dict(
            device_aligned=device,
            polar_aligned=polar,
            device_clean=device,
            polar_clean=polar,
            trimmed=0,
            segs=[],
            seg_meta=[(start, start + size, 0, size) for start, _, size in blocks],
            pair_blocks=blocks,
        )
    else:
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
    if prealigned:
        for start, _, size in blocks:
            metrics = group_metrics(device[start : start + size], polar[start : start + size])
            result["segs"].append(
                dict(
                    lag=0,
                    n=size,
                    mae_c=metrics["mae"],
                    mae_r=metrics["mae"],
                    abs_dR=metrics["dR"],
                    rmd=metrics["rmd"],
                    rmp=metrics["rmp"],
                )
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
        n_segments=len(result["pair_blocks"]),
        warnings=list(warnings or []),
        align=result,
        aligned_device=aligned_device,
        aligned_polar=aligned_polar,
        final_device=removed["dev2"],
        final_polar=removed["pol2"],
        mask=removed["mask"],
        kinds=removed["kinds"],
    )
    _trace_events(record, device, polar, source_events, prealigned)
    record.criterion_pass = {
        criterion.label: criterion.matches(record.metric(criterion.metric))
        for criterion in rule.criteria
    }
    record.overall_pass = bool(record.n - record.n_art) and all(record.criterion_pass.values())
    return record


def run_hrv_analysis(
    source: Path,
    rule: HrvRule,
    output: Path,
    *,
    report: str = "all",
    progress: Optional[ProgressCallback] = None,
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
            source_events: dict = {}
            device, polar, warnings = load_pair_sequences(item, source_events)
            record = process_pair(
                item.name,
                item.category,
                device,
                polar,
                rule,
                device_source=item.device_label,
                polar_source=item.polar_label,
                warnings=warnings,
                prealigned=item.prealigned_path is not None,
                source_events=source_events,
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
    events_path = output / "hrv_events.csv"
    with events_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0].events[0]))
        writer.writeheader()
        for record in records:
            writer.writerows(record.events)
    xlsx_path: Optional[Path] = None
    ppt_path: Optional[Path] = None
    markdown_path: Optional[Path] = None
    if rule.reports.xlsx:
        xlsx_path = export_hrv_xlsx(summary, output / "hrv_result.xlsx")
    if report in {"pptx", "all"} and rule.reports.ppt:
        ppt_path = generate_hrv_report(
            summary,
            output / "analysis_report.pptx",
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
        events_path=events_path,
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
