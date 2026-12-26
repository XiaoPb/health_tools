"""分析结果的 JSON、CSV、Markdown 和 PPT 输出。"""

from __future__ import annotations

import csv
import fnmatch
import json
import math
import posixpath
import re
from copy import copy, deepcopy
from importlib.resources import files
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from health_tools.core.analysis.models import AnalysisRecord

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial Unicode MS"]
plt.rcParams["axes.unicode_minus"] = False


def _accuracy_thresholds(
    thresholds: Optional[Sequence[float]],
) -> Tuple[float, ...]:
    from health_tools.utils.accuracy import (
        DEFAULT_ACCURACY_THRESHOLDS,
        normalize_accuracy_thresholds,
    )

    return normalize_accuracy_thresholds(thresholds) or DEFAULT_ACCURACY_THRESHOLDS


def _accuracy_keys(thresholds: Optional[Sequence[float]]) -> List[str]:
    from health_tools.utils.accuracy import format_accuracy_threshold

    return [
        f"within_{format_accuracy_threshold(value)}" for value in _accuracy_thresholds(thresholds)
    ]


def _error_unit(records: Sequence[AnalysisRecord]) -> str:
    return "百分点" if records and records[0].analysis_type == "spo2" else "bpm"


def _column_description(records: Sequence[AnalysisRecord]) -> str:
    if not records:
        return ""
    features = records[0].features
    ref, pred = features.get("ref_column"), features.get("pred_column")
    return f"参考列 {ref}，算法列 {pred}" if ref and pred else ""


def _check_summary(record: AnalysisRecord) -> str:
    parts = [_quality_summary(record)]
    features = record.features
    if record.analysis_type == "spo2":
        parts.append("血氧金标质量暂不评价")
    elif features.get("review_status") == "pending" and "待复审" not in parts[0]:
        parts.append("心率金标待复审")
    if features.get("expected_hz"):
        measured = features.get("detected_hz")
        actual = features.get("run_hz")
        parts.append(
            f"理论 25 Hz，检测 {measured or '未知'} Hz（{features.get('rate_source') or '来源未知'}），跑库"
            + (f" {actual} Hz" if actual else "未执行")
        )
        if measured and float(measured) != 25:
            parts.append("偏离理论频率")
    return "；".join(parts)


def _quality_summary(record: AnalysisRecord) -> str:
    errors = record.features.get("stage_errors", {})
    if "check" in errors:
        return str(errors["check"])
    missing = record.features.get("missing_columns")
    if missing:
        return "缺少配对列：" + "、".join(missing)
    failures = record.features.get("check_failures", [])
    if failures:
        return "检查失败：" + "、".join(failures)
    status = record.features.get("check_status")
    if record.features.get("review_status") == "pending" and status != "FAIL":
        return "心率金标待复审"
    if status in {"WARNING", "UNKNOWN"}:
        return "检查警告" if status == "WARNING" else "检查证据不足"
    if status == "PASS":
        return "检查通过"
    if status == "FAIL":
        return "检查失败"
    return "未检查或缺少检查结果"


def _accuracy_rows(
    records: List[AnalysisRecord], accuracy_thresholds: Optional[Sequence[float]] = None
) -> List[Dict[str, Any]]:
    groups: Dict[str, List[AnalysisRecord]] = {"整体": records}
    for record in records:
        groups.setdefault(record.scene, []).append(record)
    reference = "血氧参考" if records and records[0].analysis_type == "spo2" else "Polar"
    labels = {
        "online": f"Online vs {reference}",
        "offline": f"Offline vs {reference}",
        "comp": f"Comp vs {reference}",
        "online_vs_offline": "Online vs Offline",
    }
    accuracy_keys = _accuracy_keys(accuracy_thresholds)
    rows: List[Dict[str, Any]] = []
    for name, items in groups.items():
        comparison_items: Dict[str, List[Dict[str, Any]]] = {}
        for item in items:
            comparisons = item.metrics.get("comparisons")
            if isinstance(comparisons, dict) and comparisons:
                for comparison, metrics in comparisons.items():
                    if isinstance(metrics, dict) and int(metrics.get("samples") or 0) > 0:
                        comparison_items.setdefault(str(comparison), []).append(metrics)
            elif int(item.metrics.get("samples") or 0) > 0:
                comparison_items.setdefault("online", []).append(item.metrics)
        names = ["online", "offline"]
        if comparison_items.get("comp"):
            names.append("comp")
        if comparison_items.get("online_vs_offline"):
            names.append("online_vs_offline")
        for comparison in names:
            metrics_list = comparison_items.get(comparison, [])
            samples = sum(int(metrics.get("samples") or 0) for metrics in metrics_list)
            row: Dict[str, Any] = {
                "comparison": labels[comparison],
                "scene": name,
                "files": len(metrics_list),
                "samples": samples,
                "available": samples > 0,
                "mae": None,
                "max_error": None,
                **{key: None for key in accuracy_keys},
            }
            if samples:
                for metric in ("mae", *accuracy_keys):
                    row[metric] = (
                        sum(
                            float(values.get(metric) or 0) * int(values.get("samples") or 0)
                            for values in metrics_list
                        )
                        / samples
                    )
                row["max_error"] = max(
                    float(values.get("max_error") or 0) for values in metrics_list
                )
            rows.append(row)
    return rows


def _cause_counts(records: List[AnalysisRecord]) -> List[Dict[str, Any]]:
    counts: Dict[tuple, int] = {}
    labels = {"raw": "原始数据", "reference": "参考数据", "algorithm": "算法性能边界"}
    for record in records:
        if not record.abnormal:
            continue
        cause = record.cause or {}
        origin = str(cause.get("origin", "unknown"))
        title = str(cause.get("title") or record.conclusion)
        key = (labels.get(origin, "未确定"), title)
        counts[key] = counts.get(key, 0) + 1
    return [
        {"category": category, "cause": cause, "files": count}
        for (category, cause), count in sorted(counts.items())
    ]


def _abnormal_rows(records: Sequence[AnalysisRecord]) -> List[Dict[str, Any]]:
    grouped: Dict[Tuple[str, str], List[AnalysisRecord]] = {}
    for record in records:
        scene = record.scene_label or record.scene or "unknown"
        kind = record.primary_classification
        if kind == "normal" and record.abnormal:
            kind = str((record.cause or {}).get("title") or record.conclusion)
        grouped.setdefault((scene, kind), []).append(record)
    rows: List[Dict[str, Any]] = []
    for (scene, kind), items in sorted(grouped.items()):
        total = len(items)
        excluded = sum(1 for item in items if item.excluded)
        channels: Dict[str, List[float]] = {}
        for item in items:
            for channel, ratio in item.channel_abnormal_ratio.items():
                channels.setdefault(str(channel), []).append(float(ratio))
        if not channels:
            channels = {"-": []}
        for channel, ratios in sorted(channels.items()):
            rows.append(
                {
                    "scene": scene,
                    "type": kind,
                    "total": total,
                    "excluded": excluded,
                    "remaining": total - excluded,
                    "count": sum(1 for item in items if item.abnormal),
                    "channel": channel,
                    "ratio": (sum(ratios) / len(ratios) if ratios else None),
                }
            )
    return rows


def _populate_abnormal(
    slide, rows: Sequence[Dict[str, Any]], page_number: int = 1, page_count: int = 1
) -> None:
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import PP_PLACEHOLDER
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    title = _placeholder(slide, PP_PLACEHOLDER.TITLE)
    content = _placeholder(slide, PP_PLACEHOLDER.OBJECT)
    body = _body_shape(slide)
    if title:
        _set_text(
            title, "异常数据统计" + (f"（{page_number}/{page_count}）" if page_count > 1 else "")
        )
    if body:
        _set_compact_body_text(body, "按场景和异常类型统计；剔除指分类规则排除的数据。")
    if not content:
        return
    left, top, width = content.left, content.top, content.width
    content._element.getparent().remove(content._element)
    row_height = Inches(0.38)
    table = slide.shapes.add_table(
        len(rows) + 1, 8, left, top, width, row_height * (len(rows) + 1)
    ).table
    ratios = (0.14, 0.19, 0.09, 0.09, 0.09, 0.09, 0.11, 0.20)
    for column, ratio in zip(table.columns, ratios):
        column.width = int(width * ratio)
    headers = ["场景", "异常类型", "总数", "剔除", "剩余", "数量", "通道", "通道占比"]
    for row_index, values in enumerate(
        [
            headers,
            *[
                [
                    r["scene"],
                    r["type"],
                    str(r["total"]),
                    str(r["excluded"]),
                    str(r["remaining"]),
                    str(r["count"]),
                    r["channel"],
                    "-" if r["ratio"] is None else f"{r['ratio']:.1f}%",
                ]
                for r in rows
            ],
        ]
    ):
        for column, value in enumerate(values):
            cell = table.cell(row_index, column)
            cell.text = str(value)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = Inches(0.03)
            cell.margin_right = Inches(0.03)
            cell.fill.solid()
            if row_index == 0:
                cell.fill.fore_color.rgb = RGBColor(13, 110, 253)
            elif row_index % 2 == 0:
                cell.fill.fore_color.rgb = RGBColor(238, 246, 255)
            else:
                cell.fill.fore_color.rgb = RGBColor(255, 255, 255)
            for paragraph in cell.text_frame.paragraphs:
                paragraph.alignment = PP_ALIGN.CENTER
                for run in paragraph.runs:
                    run.font.name = "微软雅黑"
                    run.font.size = Pt(9 if row_index else 9.5)
                    if row_index == 0:
                        run.font.bold = True
                        run.font.color.rgb = RGBColor(255, 255, 255)
                    else:
                        run.font.color.rgb = RGBColor(24, 42, 66)
    _remove_secondary_picture(slide)


def _plain(record: AnalysisRecord) -> Dict[str, Any]:
    return {
        "file": record.file,
        "source": record.source,
        "analysis_type": record.analysis_type,
        "scene": record.scene,
        "scene_label": record.scene_label,
        "activity": record.activity,
        "focused": record.focused,
        "features": record.features,
        "metrics": record.metrics,
        "segments": [segment.__dict__ for segment in record.segments],
        "psd": record.psd,
        "cause": record.cause,
        "conclusion": record.conclusion,
        "confidence": record.confidence,
        "notes": record.notes,
        "warnings": record.warnings,
        "figure": record.figure,
        "secondary_figure": record.secondary_figure,
    }


def write_evidence_figure(record: AnalysisRecord, output: Path):
    output.parent.mkdir(parents=True, exist_ok=True)
    interval = np.asarray(record.plot_data.get("sample_interval", []), dtype=float)
    interval_time = np.asarray(record.plot_data.get("interval_time", []), dtype=float)
    if not len(interval) or not len(interval_time):
        return None
    fig, axis = plt.subplots(1, 1, figsize=(14, 5))
    axis.plot(interval_time, interval, color="#ef5350", linewidth=0.8)
    axis.axhline(np.nanmedian(interval), color="#212121", linestyle="--", label="中位间隔")
    axis.set_title(f"{record.file} | 采样间隔异常")
    axis.set_ylabel("采样间隔 (s)")
    axis.set_xlabel("时间 (s)")
    axis.legend(loc="upper right")
    axis.grid(alpha=0.2)
    fig.tight_layout()
    fig.savefig(output, dpi=150)
    plt.close(fig)
    record.figure = str(output)
    return output


def write_structured(
    records: Iterable[AnalysisRecord],
    output_dir: Path,
    accuracy_thresholds: Optional[Sequence[float]] = None,
) -> List[Path]:
    records = list(records)
    accuracy_keys = _accuracy_keys(accuracy_thresholds)
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = output_dir / "analysis_summary.json"
    summary.write_text(
        json.dumps([_plain(record) for record in records], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    detail = output_dir / "file_diagnosis.csv"
    with detail.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "file",
                "scene",
                "scene_label",
                "focused",
                "conclusion",
                "confidence",
                "cause",
                "evidence",
                "warnings",
                "actions",
                "mae",
                "max_error",
                "error_ratio",
                *accuracy_keys,
            ],
        )
        writer.writeheader()
        for record in records:
            cause = record.cause or {}
            writer.writerow(
                {
                    "file": record.file,
                    "scene": record.scene,
                    "scene_label": record.scene_label or record.scene,
                    "focused": record.focused,
                    "conclusion": record.conclusion,
                    "confidence": round(record.confidence, 3),
                    "cause": cause.get("title", ""),
                    "evidence": record.notes[0] if record.notes else "",
                    "warnings": "；".join(record.warnings),
                    "actions": "；".join(cause.get("actions", [])),
                    "mae": record.metrics.get("mae", ""),
                    "max_error": record.metrics.get("max_error", ""),
                    "error_ratio": record.metrics.get("error_ratio", ""),
                    **{key: record.metrics.get(key, "") for key in accuracy_keys},
                }
            )
    segments = output_dir / "segment_diagnosis.csv"
    with segments.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "file",
                "start_s",
                "end_s",
                "samples",
                "mean_error",
                "max_error",
                "kind",
                "start_row",
                "end_row",
                "start_frame",
                "end_frame",
                "state",
                "orientation",
                "primary_cause",
                "associated",
                "channels",
                "motion_rms",
                "frequency_evidence",
                "figure",
                "reason",
                "sampling_hz",
                "ir_minus_red_ms",
                "criteria",
                "cause_status",
                "reference_status",
                "reference_valid_samples",
                "boundary_reasons",
                "segment_id",
                "filter",
                "polar_review",
                "acc_minus_ppg_ms",
                "review",
            ],
        )
        writer.writeheader()
        for record in records:
            for segment in record.segments:
                writer.writerow({"file": record.file, "kind": "error", **segment.__dict__})
            for window in record.features.get("signal_windows", []):
                row = {k: window.get(k) for k in writer.fieldnames if k in window}
                for key, value in row.items():
                    if isinstance(value, (dict, list)):
                        row[key] = json.dumps(value, ensure_ascii=False)
                row.update(
                    file=record.file,
                    kind="signal",
                    samples=window["end_row"] - window["start_row"],
                    associated="|".join(window.get("causes", [])[1:]),
                    channels=json.dumps(window["channels"], ensure_ascii=False),
                    frequency_evidence=json.dumps(
                        window.get("frequency_evidence"), ensure_ascii=False
                    ),
                    criteria=json.dumps(record.features.get("signal_criteria"), ensure_ascii=False),
                    review="按原始行核对相邻窗口及各通道原波、滤波和运动证据",
                )
                writer.writerow(row)
    return [summary, detail, segments]


def write_markdown(
    records: Iterable[AnalysisRecord],
    output: Path,
    accuracy_thresholds: Optional[Sequence[float]] = None,
    accuracy_inclusive: bool = False,
) -> Path:
    from health_tools.utils.accuracy import format_accuracy_threshold

    records = list(records)
    thresholds = _accuracy_thresholds(accuracy_thresholds)
    accuracy_keys = _accuracy_keys(thresholds)
    output.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# PPG 数据分析报告", "", f"文件数：{len(records)}", ""]
    if _column_description(records):
        lines.extend([_column_description(records), ""])
    counts: Dict[str, int] = {}
    for record in records:
        counts[record.conclusion] = counts.get(record.conclusion, 0) + 1
    lines.extend(
        ["## 批次结论", "", "；".join(f"{key}: {value}" for key, value in counts.items()), ""]
    )
    lines.extend(
        [
            "## 整体准确度对比",
            "",
            "绝对误差"
            + ("不超过" if accuracy_inclusive else "小于")
            + "对应阈值的有效样本占比如下。",
            "",
            "| 对比对象 | 场景 | 文件数 | 样本数 | MAE | 最大误差 | "
            + " | ".join(
                f"±{format_accuracy_threshold(value)} {_error_unit(records)}"
                for value in thresholds
            )
            + " |",
            "|---|---|---:|---:|---:|---:|" + "---:|" * len(thresholds),
        ]
    )
    for row in _accuracy_rows(records, thresholds):
        if row["available"]:
            values = (
                f"{row['mae']:.2f}",
                f"{row['max_error']:.2f}",
                *(f"{row[key]:.1f}%" for key in accuracy_keys),
            )
            files = str(row["files"])
            samples = str(row["samples"])
        else:
            files, samples = "0", "-"
            values = ("未执行", "-", *("-" for _ in accuracy_keys))
        lines.append(
            f"| {row['comparison']} | {row['scene']} | {files} | {samples} | "
            + " | ".join(values)
            + " |"
        )
    lines.extend(
        [
            "",
            "## 异常数据归类",
            "",
            "| 来源 | 具体原因 | 文件数 |",
            "|---|---|---:|",
        ]
    )
    cause_rows = _cause_counts(records)
    if cause_rows:
        for row in cause_rows:
            lines.append(f"| {row['category']} | {row['cause']} | {row['files']} |")
    else:
        lines.append("| - | 未发现异常数据 | 0 |")
    lines.append("")
    for record in records:
        lines.extend(
            [
                f"## {record.file}",
                "",
                f"- 场景：{record.scene_label or record.scene}",
                f"- 结论：{record.conclusion}",
                f"- 置信度：{record.confidence:.0%}",
                f"- 数据检查：{_check_summary(record)}",
            ]
        )
        if "measured_scene" in record.features:
            lines.append(
                f"- 实测运动状态：{record.features['measured_scene']}，"
                f"声明与实测冲突：{'是' if record.features.get('scene_conflict') else '未发现'}"
            )
        if record.metrics.get("samples") == 0:
            lines.append("- 无有效配对，无法判断相对金标的误差。")
        if record.cause:
            lines.append(f"- 可能原因：{record.cause.get('title', '')}")
        if record.notes:
            lines.append(f"- 证据：{record.notes[0]}")
        if record.warnings:
            lines.append(f"- 警告：{'；'.join(record.warnings)}")
        actions = (record.cause or {}).get("actions", [])
        if actions:
            lines.append(f"- 原始数据措施：{'；'.join(actions)}")
        if record.figure:
            figure_path = Path(record.figure)
            try:
                image_ref = figure_path.relative_to(output.parent).as_posix()
            except ValueError:
                image_ref = figure_path.resolve().as_uri()
            lines.extend(["", f"![证据图]({image_ref})"])
        lines.append("")
    output.write_text("\n".join(lines), encoding="utf-8")
    return output


def _duplicate_slide(prs, source):
    from copy import deepcopy

    slide = _add_slide_before_ending(prs, source.slide_layout)
    for shape in list(slide.shapes):
        shape._element.getparent().remove(shape._element)
    for shape in source.shapes:
        slide.shapes._spTree.insert_element_before(deepcopy(shape._element), "p:extLst")
    return slide


def _add_slide_before_ending(prs, layout):
    slide = prs.slides.add_slide(layout)
    slide_id = prs.slides._sldIdLst[-1]
    prs.slides._sldIdLst.remove(slide_id)
    prs.slides._sldIdLst.insert(len(prs.slides._sldIdLst) - 1, slide_id)
    return slide


def _text_shapes(slide):
    return [shape for shape in slide.shapes if getattr(shape, "has_text_frame", False)]


def _set_text(shape, text: str) -> None:
    shape.text_frame.clear()
    paragraph = shape.text_frame.paragraphs[0]
    paragraph.text = text


def _replace_text_preserving_style(shape, text: str) -> None:
    paragraphs = shape.text_frame.paragraphs
    if paragraphs and paragraphs[0].runs:
        paragraphs[0].runs[0].text = text
        for run in paragraphs[0].runs[1:]:
            run.text = ""
        for paragraph in paragraphs[1:]:
            for run in paragraph.runs:
                run.text = ""
    else:
        _set_text(shape, text)


def _placeholder(slide, placeholder_type):
    return next(
        (
            shape
            for shape in slide.shapes
            if shape.is_placeholder and shape.placeholder_format.type == placeholder_type
        ),
        None,
    )


def _filename_shape(slide):
    from pptx.enum.shapes import PP_PLACEHOLDER

    named = next(
        (
            shape
            for shape in slide.shapes
            if shape.name in {"文件名副标题", "文本框 8", "文本占位符 4"}
        ),
        None,
    )
    if named is not None:
        return named
    subtitle = _placeholder(slide, PP_PLACEHOLDER.SUBTITLE)
    if subtitle:
        return subtitle
    return None


def _body_shape(slide):
    named = next(
        (shape for shape in slide.shapes if shape.name == "文本占位符 5"),
        None,
    )
    if named is not None:
        return named
    from pptx.enum.shapes import PP_PLACEHOLDER

    return _placeholder(slide, PP_PLACEHOLDER.BODY)


def _check_shape(slide):
    return next(
        (shape for shape in slide.shapes if shape.name == "内容占位符 6"),
        None,
    )


def _primary_picture(slide):
    named = next(
        (
            shape
            for shape in slide.shapes
            if shape.name in {"内容占位符 1", "内容占位符 3", "主图占位符"}
        ),
        None,
    )
    if named is not None:
        return named
    from pptx.enum.shapes import PP_PLACEHOLDER

    objects = [
        shape
        for shape in slide.shapes
        if shape.is_placeholder
        and shape.placeholder_format.type == PP_PLACEHOLDER.OBJECT
        and shape.name not in {"内容占位符 6", "内容占位符 2", "副图占位符"}
    ]
    return min(objects, key=lambda shape: shape.top) if objects else None


def _remove_secondary_picture(slide) -> None:
    from pptx.enum.shapes import PP_PLACEHOLDER

    secondary = next(
        (shape for shape in slide.shapes if shape.name == "副图占位符"),
        None,
    )
    if secondary is None:
        secondary = _placeholder(slide, PP_PLACEHOLDER.PICTURE)
    if secondary:
        secondary._element.getparent().remove(secondary._element)


def _secondary_picture(slide):
    from pptx.enum.shapes import PP_PLACEHOLDER

    named = next(
        (shape for shape in slide.shapes if shape.name in {"副图占位符", "内容占位符 2"}),
        None,
    )
    if named is not None:
        return named
    objects = [
        shape
        for shape in slide.shapes
        if shape.is_placeholder and shape.placeholder_format.type == PP_PLACEHOLDER.OBJECT
    ]
    return max(objects, key=lambda shape: shape.top) if len(objects) > 1 else None


def _set_compact_body_text(shape, text: str) -> None:
    _set_text(shape, text)
    for paragraph in shape.text_frame.paragraphs:
        paragraph.line_spacing = 1
        paragraph.space_before = 0
        paragraph.space_after = 0


def _compact_warnings(warnings: Sequence[str], max_chars: int = 240) -> str:
    unique = list(dict.fromkeys(str(item).strip() for item in warnings if str(item).strip()))
    text = "；".join(unique)
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3].rstrip("；，。 ") + "..."


def _add_picture(slide, placeholder, image_path: str) -> None:
    from PIL import Image

    left, top, width, height = (
        placeholder.left,
        placeholder.top,
        placeholder.width,
        placeholder.height,
    )
    placeholder._element.getparent().remove(placeholder._element)
    with Image.open(image_path) as image:
        image_ratio = image.width / image.height
    area_ratio = width / height
    if image_ratio >= area_ratio:
        picture = slide.shapes.add_picture(image_path, left, top, width=width)
        picture.top = top + (height - picture.height) // 2
    else:
        picture = slide.shapes.add_picture(image_path, left, top, height=height)
        picture.left = left + (width - picture.width) // 2


def _populate_content(
    slide,
    title_text: str,
    body_text: str,
    figure: str = "",
    subtitle_text: str = "",
    secondary_figure: str = "",
    check_text: str = "",
    warnings: Sequence[str] = (),
) -> None:
    from pptx.enum.shapes import PP_PLACEHOLDER

    title = _placeholder(slide, PP_PLACEHOLDER.TITLE)
    body = _body_shape(slide)
    content = _primary_picture(slide)
    subtitle = _filename_shape(slide)
    secondary = _secondary_picture(slide)
    check_shape = _check_shape(slide)
    if title:
        _set_text(title, title_text)
    if subtitle:
        _set_text(subtitle, subtitle_text)
    if body:
        if warnings:
            body_text = f"{body_text}\n复审警告：{_compact_warnings(warnings)}"
        _set_compact_body_text(body, body_text)
    if check_shape:
        _set_text(check_shape, check_text)
    if content:
        if figure:
            _add_picture(slide, content, figure)
        else:
            content._element.getparent().remove(content._element)
    if secondary:
        if secondary_figure:
            _add_picture(slide, secondary, secondary_figure)
        else:
            secondary._element.getparent().remove(secondary._element)


def _record_key(record: AnalysisRecord) -> str:
    value = str(record.file).replace("\\", "/").strip()
    return posixpath.normpath(value)


def _record_specificity(record: AnalysisRecord) -> Tuple[int, int, float, int]:
    conclusion_rank = {"": -1, "未发现异常": 0, "证据不足": 1}.get(record.conclusion, 2)
    return (
        conclusion_rank,
        int(bool(record.cause)),
        float(record.confidence),
        len(record.conclusion),
    )


def _is_empty_value(value: Any) -> bool:
    if value is None or (isinstance(value, str) and not value):
        return True
    return isinstance(value, (list, tuple, set, dict)) and not value


def _merge_record(target: AnalysisRecord, candidate: AnalysisRecord) -> None:
    target.focused = target.focused or candidate.focused
    target.notes = list(dict.fromkeys([*target.notes, *candidate.notes]))
    target.warnings = list(dict.fromkeys([*target.warnings, *candidate.warnings]))
    target.classification = list(dict.fromkeys([*target.classification, *candidate.classification]))
    target.exclusion_reasons = list(
        dict.fromkeys([*target.exclusion_reasons, *candidate.exclusion_reasons])
    )
    target.excluded = target.excluded or candidate.excluded
    for channel, ratio in candidate.channel_abnormal_ratio.items():
        if channel not in target.channel_abnormal_ratio:
            target.channel_abnormal_ratio[channel] = ratio
    if not target.figure and candidate.figure:
        target.figure = candidate.figure
    if not target.secondary_figure and candidate.secondary_figure:
        target.secondary_figure = candidate.secondary_figure
    if not target.segments and candidate.segments:
        target.segments = deepcopy(candidate.segments)
    for name in ("features", "metrics", "psd", "plot_data"):
        current = getattr(target, name)
        for key, value in getattr(candidate, name).items():
            if key not in current or _is_empty_value(current[key]):
                current[key] = deepcopy(value)
    if _record_specificity(candidate) > _record_specificity(target):
        target.conclusion = candidate.conclusion
        target.cause = deepcopy(candidate.cause)
        target.confidence = candidate.confidence
    elif not target.cause and candidate.cause:
        target.cause = deepcopy(candidate.cause)
    if not target.scene_label and candidate.scene_label:
        target.scene_label = candidate.scene_label
    if target.scene == "unknown" and candidate.scene != "unknown":
        target.scene = candidate.scene
    if target.activity == "other" and candidate.activity != "other":
        target.activity = candidate.activity


def _copy_record(record: AnalysisRecord) -> AnalysisRecord:
    result = copy(record)
    result.features = dict(record.features)
    result.metrics = dict(record.metrics)
    result.segments = list(record.segments)
    result.psd = dict(record.psd)
    result.cause = deepcopy(record.cause)
    result.notes = list(record.notes)
    result.warnings = list(record.warnings)
    result.plot_data = dict(record.plot_data)
    result.classification = list(record.classification)
    result.channel_abnormal_ratio = dict(record.channel_abnormal_ratio)
    result.exclusion_reasons = list(record.exclusion_reasons)
    return result


def _deduplicate_records(records: Iterable[AnalysisRecord]) -> List[AnalysisRecord]:
    merged: Dict[str, AnalysisRecord] = {}
    for record in records:
        key = _record_key(record)
        if key not in merged:
            merged[key] = _copy_record(record)
            continue
        _merge_record(merged[key], record)
    return list(merged.values())


def _accuracy_metrics_for_record(record: AnalysisRecord) -> Dict[str, Any]:
    """Return the most useful accuracy comparison for record-level ordering."""
    comparisons = record.metrics.get("comparisons")
    if isinstance(comparisons, dict):
        preferred = comparisons.get("online")
        if not isinstance(preferred, dict):
            preferred = next(
                (value for value in comparisons.values() if isinstance(value, dict)), None
            )
        if isinstance(preferred, dict) and int(preferred.get("samples") or 0) > 0:
            return preferred
    for values in (record.metrics, record.psd, record.features):
        if isinstance(values, dict) and int(values.get("samples") or 0) > 0:
            return values
    return record.metrics


def _record_accuracy_value(record: AnalysisRecord) -> float:
    metrics = _accuracy_metrics_for_record(record)
    within_values: List[float] = []
    for key, value in metrics.items():
        if not str(key).startswith("within_"):
            continue
        try:
            within_values.append(float(value))
        except (TypeError, ValueError):
            continue
    if within_values:
        return min(within_values)
    try:
        return 100.0 - float(metrics.get("mae") or 0.0)
    except (TypeError, ValueError):
        return 100.0


def _record_max_error(record: AnalysisRecord) -> float:
    metrics = _accuracy_metrics_for_record(record)
    try:
        return float(metrics.get("max_error") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _is_low_accuracy(record: AnalysisRecord) -> bool:
    """Identify normal records that have concrete accuracy-deviation evidence."""
    for values in (record.metrics, record.psd, record.features):
        if not isinstance(values, dict):
            continue
        if values.get("low_accuracy") or values.get("algorithm_low_accuracy"):
            return True
        if values.get("algorithm_abnormal"):
            return True
        try:
            if float(values.get("error_ratio") or 0.0) > 0:
                return True
        except (TypeError, ValueError):
            pass
        for key, value in values.items():
            if not str(key).startswith("within_"):
                continue
            try:
                if int(values.get("samples") or 0) > 0 and float(value) < 100.0:
                    return True
            except (TypeError, ValueError):
                continue
    return (
        bool(record.segments)
        or bool(record.warnings)
        or (record.abnormal and bool(record.figure))
        or "algorithm_low_accuracy" in record.classification
    )


def _detail_records(
    records: Iterable[AnalysisRecord],
    *,
    include_categories: Sequence[str] = (),
    focus: Sequence[str] = (),
) -> List[AnalysisRecord]:
    """Select and order one evidence page per logical record.

    Normal records are shown only when they contain low-accuracy evidence. Explicit
    categories and file globs broaden the selection; the existing ``focused`` flag
    remains an equivalent file-level override.
    """
    include = {str(category).strip() for category in include_categories if str(category).strip()}
    normalized_focus = [str(pattern).replace("\\", "/") for pattern in focus]
    selected: List[AnalysisRecord] = []
    for record in records:
        labels = set(record.classification) or {record.primary_classification}
        category_match = bool(labels & include)
        file_name = str(record.file).replace("\\", "/")
        file_focus = record.focused or any(
            fnmatch.fnmatchcase(file_name, pattern)
            or fnmatch.fnmatchcase(Path(file_name).name, pattern)
            for pattern in normalized_focus
        )
        category_focus = bool(labels & set(normalized_focus))
        default_match = record.primary_classification == "normal" and _is_low_accuracy(record)
        legacy_match = record.conclusion == "证据不足" and bool(record.figure)
        if default_match or category_match or file_focus or category_focus or legacy_match:
            selected.append(record)
    return sorted(
        selected,
        key=lambda record: (
            record.primary_classification,
            _record_accuracy_value(record),
            -_record_max_error(record),
            _record_key(record),
        ),
    )


def _populate_summary(slide, records: List[AnalysisRecord]) -> str:
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import PP_PLACEHOLDER
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    causes = _cause_counts(records)
    body_lines = [f"{row['category']}：{row['cause']}（{row['files']}）" for row in causes] or [
        "未发现异常数据"
    ]
    title = _placeholder(slide, PP_PLACEHOLDER.TITLE)
    body = _body_shape(slide)
    content = _placeholder(slide, PP_PLACEHOLDER.OBJECT)
    subtitle = _filename_shape(slide)
    if title:
        _set_text(title, "批次分析结论")
    if body:
        _set_text(body, "异常数据归类\n" + "\n".join(body_lines))
    if subtitle:
        _set_text(subtitle, "")
    if content:
        left, top, width = content.left, content.top, content.width
        content._element.getparent().remove(content._element)
        row_height = Inches(0.42)
        cause_rows = causes or [{"category": "-", "cause": "未发现异常数据", "files": 0}]
        table_height = row_height * (len(cause_rows) + 1)
        table = slide.shapes.add_table(len(cause_rows) + 1, 3, left, top, width, table_height).table
        column_ratios = (0.22, 0.63, 0.15)
        for column, ratio in zip(table.columns, column_ratios):
            column.width = int(width * ratio)
        for row in table.rows:
            row.height = row_height
        headers = ["来源", "具体原因", "文件数"]
        for column, header in enumerate(headers):
            cell = table.cell(0, column)
            cell.text = header
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = Inches(0.04)
            cell.margin_right = Inches(0.04)
            cell.margin_top = Inches(0.02)
            cell.margin_bottom = Inches(0.02)
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor(13, 110, 253)
            for paragraph in cell.text_frame.paragraphs:
                paragraph.alignment = PP_ALIGN.CENTER
                for run in paragraph.runs:
                    run.font.color.rgb = RGBColor(255, 255, 255)
                    run.font.bold = True
                    run.font.size = Pt(11)
        for row_index, row in enumerate(cause_rows, 1):
            values = [row["category"], row["cause"], str(row["files"])]
            for column, value in enumerate(values):
                cell = table.cell(row_index, column)
                cell.text = value
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.margin_left = Inches(0.04)
                cell.margin_right = Inches(0.04)
                cell.margin_top = Inches(0.02)
                cell.margin_bottom = Inches(0.02)
                if row_index % 2 == 0:
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = RGBColor(238, 246, 255)
                for paragraph in cell.text_frame.paragraphs:
                    paragraph.alignment = PP_ALIGN.CENTER
                    for run in paragraph.runs:
                        run.font.name = "微软雅黑"
                        run.font.size = Pt(11)
    _remove_secondary_picture(slide)
    return "\n".join(body_lines)


def _populate_accuracy(
    slide,
    rows: List[Dict[str, Any]],
    thresholds: Sequence[float],
    accuracy_inclusive: bool = False,
    page_number: int = 1,
    page_count: int = 1,
    unit: str = "bpm",
) -> None:
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import PP_PLACEHOLDER
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    from health_tools.utils.accuracy import format_accuracy_threshold

    title = _placeholder(slide, PP_PLACEHOLDER.TITLE)
    content = _placeholder(slide, PP_PLACEHOLDER.OBJECT)
    body = _body_shape(slide)
    subtitle = _filename_shape(slide)
    if title:
        title_text = "整体准确度对比"
        if page_count > 1:
            title_text += f"（{page_number}/{page_count}）"
        _set_text(title, title_text)
    thresholds = tuple(thresholds)
    accuracy_keys = _accuracy_keys(thresholds)
    threshold_labels = " / ".join(f"±{format_accuracy_threshold(value)}" for value in thresholds)
    if body:
        relation = "不超过" if accuracy_inclusive else "小于"
        _set_text(body, f"{threshold_labels} {unit} 为绝对误差{relation}对应阈值的有效样本占比。")
    if subtitle:
        _set_text(subtitle, "")
    if not content:
        _remove_secondary_picture(slide)
        return
    left, top, width = content.left, content.top, content.width
    content._element.getparent().remove(content._element)
    row_height = Inches(0.46)
    table = slide.shapes.add_table(
        len(rows) + 1,
        6 + len(thresholds),
        left,
        top,
        width,
        row_height * (len(rows) + 1),
    ).table
    fixed_ratios = (0.20, 0.11, 0.08, 0.10, 0.10, 0.11)
    remaining = max(1.0 - sum(fixed_ratios), 0.0)
    threshold_ratio = remaining / len(thresholds)
    column_ratios = (*fixed_ratios, *(threshold_ratio for _ in thresholds))
    for column, ratio in zip(table.columns, column_ratios):
        column.width = int(width * ratio)
    for row in table.rows:
        row.height = row_height
    headers = [
        "对比对象",
        "场景",
        "文件数",
        "样本数",
        "MAE",
        "最大误差",
        *(f"±{format_accuracy_threshold(value)} {unit}" for value in thresholds),
    ]
    for column, header in enumerate(headers):
        cell = table.cell(0, column)
        cell.text = header
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        cell.margin_left = Inches(0.03)
        cell.margin_right = Inches(0.03)
        cell.margin_top = Inches(0.02)
        cell.margin_bottom = Inches(0.02)
        cell.fill.solid()
        cell.fill.fore_color.rgb = RGBColor(13, 110, 253)
        for paragraph in cell.text_frame.paragraphs:
            paragraph.alignment = PP_ALIGN.CENTER
            for run in paragraph.runs:
                run.font.color.rgb = RGBColor(255, 255, 255)
                run.font.bold = True
                run.font.size = Pt(10)
    for row_index, row in enumerate(rows, 1):
        if row["available"]:
            values = [
                row["comparison"],
                row["scene"],
                str(row["files"]),
                str(row["samples"]),
                f"{row['mae']:.2f}",
                f"{row['max_error']:.2f}",
                *(f"{row[key]:.1f}%" for key in accuracy_keys),
            ]
        else:
            values = [
                row["comparison"],
                row["scene"],
                "0",
                "-",
                "未执行",
                "-",
                *("-" for _ in accuracy_keys),
            ]
        for column, value in enumerate(values):
            cell = table.cell(row_index, column)
            cell.text = value
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = Inches(0.03)
            cell.margin_right = Inches(0.03)
            cell.margin_top = Inches(0.02)
            cell.margin_bottom = Inches(0.02)
            if row_index % 2 == 0:
                cell.fill.solid()
                cell.fill.fore_color.rgb = RGBColor(238, 246, 255)
            for paragraph in cell.text_frame.paragraphs:
                paragraph.alignment = PP_ALIGN.CENTER
                for run in paragraph.runs:
                    run.font.name = "微软雅黑"
                    run.font.size = Pt(10.5)
    _remove_secondary_picture(slide)


def _populate_result_summary(
    slide,
    records: Sequence[AnalysisRecord],
    thresholds: Sequence[float],
    *,
    page_number: int = 1,
    page_count: int = 1,
) -> None:
    """填充 HR/SpO2 的逐文件准确度简表与达标状态。"""
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import PP_PLACEHOLDER
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    from health_tools.utils.accuracy import format_accuracy_threshold

    title = _placeholder(slide, PP_PLACEHOLDER.TITLE)
    subtitle = _filename_shape(slide)
    body = _body_shape(slide)
    content = _placeholder(slide, PP_PLACEHOLDER.OBJECT)
    title_text = "结果简表与达标状态"
    if page_count > 1:
        title_text += f"（{page_number}/{page_count}）"
    if title:
        _set_text(title, title_text)
    if subtitle:
        _set_text(subtitle, "按文件准确度与阈值覆盖")
    if body:
        labels = " / ".join(f"±{format_accuracy_threshold(value)}" for value in thresholds)
        _set_compact_body_text(
            body,
            f"共 {len(records)} 个文件；阈值 {labels} {_error_unit(records)}。"
            "达标表示各阈值覆盖率均为 100%。",
        )
    if not content:
        _remove_secondary_picture(slide)
        return
    left, top, width = content.left, content.top, content.width
    content._element.getparent().remove(content._element)
    row_height = Inches(0.38)
    headers = [
        "文件",
        "场景",
        "MAE",
        "最大误差",
        *(f"±{format_accuracy_threshold(value)}" for value in thresholds),
        "达标",
    ]
    table = slide.shapes.add_table(
        len(records) + 1,
        len(headers),
        left,
        top,
        width,
        row_height * (len(records) + 1),
    ).table
    fixed = [0.22, 0.11, 0.09, 0.09]
    remaining = max(1.0 - sum(fixed) - 0.08, 0.10)
    fractions = [*fixed, *((remaining / len(thresholds)) for _ in thresholds), 0.08]
    for column, fraction in zip(table.columns, fractions):
        column.width = int(width * fraction)
    for column, header in enumerate(headers):
        cell = table.cell(0, column)
        cell.text = header
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        cell.fill.solid()
        cell.fill.fore_color.rgb = RGBColor(13, 110, 253)
        for paragraph in cell.text_frame.paragraphs:
            paragraph.alignment = PP_ALIGN.CENTER
            for run in paragraph.runs:
                run.font.name = "微软雅黑"
                run.font.size = Pt(9.5)
                run.font.bold = True
                run.font.color.rgb = RGBColor(255, 255, 255)
    for row_index, record in enumerate(records, 1):
        metrics = _accuracy_metrics_for_record(record)
        coverage = [
            _metric_value(metrics, f"within_{format_accuracy_threshold(value)}")
            for value in thresholds
        ]
        status = _coverage_status(coverage)
        values = [
            Path(record.file).name,
            record.scene_label or record.scene,
            _format_metric(_metric_value(metrics, "mae")),
            _format_metric(_metric_value(metrics, "max_error")),
            *("-" if value is None else f"{value:.1f}%" for value in coverage),
            status,
        ]
        for column, value in enumerate(values):
            cell = table.cell(row_index, column)
            cell.text = value
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = Inches(0.03)
            cell.margin_right = Inches(0.03)
            if row_index % 2 == 0:
                cell.fill.solid()
                cell.fill.fore_color.rgb = RGBColor(238, 246, 255)
            color, bold = RGBColor(0x33, 0x33, 0x33), False
            if value == "PASS":
                color, bold = RGBColor(0x2E, 0x7D, 0x32), True
            elif value == "FAIL":
                color, bold = RGBColor(0xC0, 0x39, 0x2B), True
            for paragraph in cell.text_frame.paragraphs:
                paragraph.alignment = PP_ALIGN.CENTER
                for run in paragraph.runs:
                    run.font.name = "微软雅黑"
                    run.font.size = Pt(9)
                    run.font.bold = bold
                    run.font.color.rgb = color
    labels = " / ".join(f"±{format_accuracy_threshold(value)}" for value in thresholds)
    if labels:
        _add_textbox(
            slide,
            [
                f"阈值 {labels} {_error_unit(records)}；准确度达标指各阈值覆盖率均为 100%，数据质量单独判定。"
            ],
            left=Inches(0.7),
            top=Inches(6.45),
            width=Inches(11.9),
            height=Inches(0.4),
            size=10.5,
        )
    _remove_secondary_picture(slide)


def _metric_value(metrics: Dict[str, Any], key: str) -> Optional[float]:
    value = metrics.get(key)
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _format_metric(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:.2f}"


def _coverage_status(values: Sequence[Optional[float]]) -> str:
    if not values or any(value is None for value in values):
        return "—"
    return "PASS" if all(float(value) >= 100.0 for value in values) else "FAIL"


def _add_textbox(
    slide,
    lines: Sequence[str],
    *,
    left,
    top,
    width,
    height,
    size: float = 12.0,
) -> None:
    """在只有标题/表格的版式上补充说明文字。"""
    from pptx.dml.color import RGBColor
    from pptx.util import Pt

    box = slide.shapes.add_textbox(left, top, width, height)
    frame = box.text_frame
    frame.word_wrap = True
    for index, line in enumerate(lines):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.line_spacing = 1.1
        run = paragraph.add_run()
        run.text = line
        run.font.name = "微软雅黑"
        run.font.size = Pt(size)
        run.font.color.rgb = RGBColor(0x33, 0x33, 0x33)


def _populate_method(slide, thresholds: Sequence[float], records: Sequence[AnalysisRecord]) -> None:
    """填充分析流程与口径说明页。"""
    from pptx.enum.shapes import PP_PLACEHOLDER
    from pptx.util import Inches

    from health_tools.utils.accuracy import format_accuracy_threshold

    title = _placeholder(slide, PP_PLACEHOLDER.TITLE)
    subtitle = _filename_shape(slide)
    body = _body_shape(slide)
    labels = " / ".join(f"±{format_accuracy_threshold(value)}" for value in thresholds)
    lines = [
        "1. check：范围、帧、时间戳、ACC、居中和 Ipd 转换；只有 FAIL 进入异常归类。",
        f"2. evaluate：按有效配对数统计误差。{_column_description(records)}",
        f"3. 准确度阈值：{labels} {_error_unit(records)}；按 strict/inclusive 配置计入。",
        "4. 原始信号：缺失、平线、饱和、基线漂移、通道一致性和运动幅度。",
        "5. PSD 证据：证据不足或 --focus 时优先离线升级并引用时频图。",
        "6. 结论优先级：参考数据 > 原始数据 > 算法机制 > 性能极限 > 未发现异常/证据不足。",
    ]
    if title:
        _set_text(title, "方法与口径")
    if subtitle:
        _set_text(subtitle, "从原始数据到结论的证据链")
    if body:
        _set_compact_body_text(body, "\n".join(lines))
    else:
        left = title.left if title else 914400
        top = (title.top + title.height + 182880) if title else 1737360
        width = title.width if title else 10972800
        _add_textbox(slide, lines, left=left, top=top, width=width, height=Inches(4.6), size=13.5)
    content = _primary_picture(slide)
    if content:
        content._element.getparent().remove(content._element)
    check_shape = _check_shape(slide)
    if check_shape:
        _set_text(check_shape, "")
    for shape in list(slide.shapes):
        if shape.is_placeholder and shape.placeholder_format.type == PP_PLACEHOLDER.OBJECT:
            shape._element.getparent().remove(shape._element)
    _remove_secondary_picture(slide)


def write_ppt(
    records: Iterable[AnalysisRecord],
    output: Path,
    accuracy_thresholds: Optional[Sequence[float]] = None,
    accuracy_inclusive: bool = False,
    fast_mode: bool = False,
    include_categories: Sequence[str] = (),
    focus: Sequence[str] = (),
    template_path: Optional[Path] = None,
    content_layout: int = 5,
) -> Path:
    try:
        from pptx import Presentation
        from pptx.enum.shapes import PP_PLACEHOLDER
    except ImportError as exc:
        raise RuntimeError("生成 PPT 需要安装 python-pptx") from exc
    template = template_path or Path(files("health_tools") / "templates" / "analysis_report.pptx")
    prs = Presentation(str(template))
    if len(prs.slides) != 3 or not 0 <= content_layout < len(prs.slide_layouts):
        raise ValueError("模板需包含封面、内容、结束三页，并提供有效的内容版式编号")
    layout = prs.slide_layouts[content_layout]
    if not any(
        shape.placeholder_format.type == PP_PLACEHOLDER.OBJECT for shape in layout.placeholders
    ):
        raise ValueError("所选内容版式缺少对象占位符")
    source_records = list(records)
    records = _deduplicate_records(source_records)
    cover = prs.slides[0]
    content = prs.slides[1]
    ending = prs.slides[-1]
    for shape in _text_shapes(cover):
        if shape.is_placeholder and shape.placeholder_format.type == PP_PLACEHOLDER.TITLE:
            _set_text(shape, "PPG 数据分析报告")
        elif shape.is_placeholder:
            _set_text(shape, "原始数据、准确度与证据归因")
    for shape in _text_shapes(ending):
        if "THANK" in shape.text.upper():
            _replace_text_preserving_style(shape, "分析完成")
    counts: Dict[str, int] = {}
    for record in source_records:
        counts[record.conclusion] = counts.get(record.conclusion, 0) + 1
    summary_text = "\n".join(f"{name}：{count} 个文件" for name, count in counts.items())
    from pptx.util import Inches

    if fast_mode:
        activity_names = {
            "rest": "静息",
            "walk": "步行",
            "run": "跑步",
            "cycle": "骑行",
            "strength": "力量训练",
            "interval": "间歇训练",
            "recovery": "恢复阶段",
            "other": "其他场景",
        }
        for record in records:
            slide = _duplicate_slide(prs, content)
            check_lines = [_check_summary(record)]
            check_metrics = record.features.get("check_channel_metrics", {})
            if isinstance(check_metrics, dict):
                for channel, metrics in check_metrics.items():
                    if isinstance(metrics, dict) and metrics.get("abnormal_ratio") is not None:
                        check_lines.append(
                            f"{channel} 异常占比 {float(metrics['abnormal_ratio']):.1f}%"
                        )
            body = "\n".join(record.notes) or _check_summary(record)
            _populate_content(
                slide,
                (
                    activity_names.get(record.activity, record.activity)
                    if record.activity and record.activity != "other"
                    else (record.scene_label or record.scene)
                ),
                body,
                record.figure or "",
                subtitle_text=record.file,
                secondary_figure=record.secondary_figure or "",
                check_text="\n".join(check_lines),
                warnings=record.warnings,
            )
        output.parent.mkdir(parents=True, exist_ok=True)
        prs.save(str(output))
        return output

    thresholds = _accuracy_thresholds(accuracy_thresholds)
    rows = _accuracy_rows(source_records, thresholds)
    summary_pages = [records[index : index + 10] for index in range(0, len(records), 10)] or [[]]
    summary_slide = _add_slide_before_ending(prs, layout)
    for page_index, page_records in enumerate(summary_pages):
        slide = summary_slide if page_index == 0 else _add_slide_before_ending(prs, layout)
        _populate_result_summary(
            slide,
            page_records,
            thresholds,
            page_number=page_index + 1,
            page_count=len(summary_pages),
        )
    method_slide = _add_slide_before_ending(prs, layout)
    _populate_method(method_slide, thresholds, source_records)
    threshold_pages = [thresholds[index : index + 3] for index in range(0, len(thresholds), 3)]
    accuracy_slide = _add_slide_before_ending(prs, layout)
    accuracy_content = _placeholder(accuracy_slide, PP_PLACEHOLDER.OBJECT)
    row_height = Inches(0.46)
    rows_per_page = (
        min(max(int(accuracy_content.height // row_height) - 1, 1), 6) if accuracy_content else 1
    )
    row_pages = [
        rows[index : index + rows_per_page] for index in range(0, len(rows), rows_per_page)
    ]
    pages = [
        (row_page, threshold_page) for row_page in row_pages for threshold_page in threshold_pages
    ]
    for page_index, (page_rows, page_thresholds) in enumerate(pages):
        slide = accuracy_slide if page_index == 0 else _add_slide_before_ending(prs, layout)
        _populate_accuracy(
            slide,
            page_rows,
            page_thresholds,
            accuracy_inclusive,
            page_index + 1,
            len(pages),
            unit=_error_unit(source_records),
        )
    abnormal_rows = _abnormal_rows(source_records)
    abnormal_slide = _add_slide_before_ending(prs, layout)
    abnormal_content = _placeholder(abnormal_slide, PP_PLACEHOLDER.OBJECT)
    abnormal_row_height = Inches(0.38)
    abnormal_per_page = (
        min(max(int(abnormal_content.height // abnormal_row_height) - 1, 1), 10)
        if abnormal_content
        else 10
    )
    abnormal_pages = [
        abnormal_rows[index : index + abnormal_per_page]
        for index in range(0, len(abnormal_rows), abnormal_per_page)
    ] or [[]]
    for page_index, page_rows in enumerate(abnormal_pages):
        slide = abnormal_slide if page_index == 0 else _add_slide_before_ending(prs, layout)
        _populate_abnormal(slide, page_rows, page_index + 1, len(abnormal_pages))
    detail_records = _detail_records(
        records,
        include_categories=include_categories,
        focus=focus,
    )
    activity_names = {
        "rest": "静息",
        "walk": "步行",
        "run": "跑步",
        "cycle": "骑行",
        "strength": "力量训练",
        "interval": "间歇训练",
        "recovery": "恢复阶段",
        "other": "其他场景",
    }
    for record in detail_records:
        slide = _duplicate_slide(prs, content)
        cause = (record.cause or {}).get("title", "无")
        origin = (record.cause or {}).get("origin")
        actions = [] if origin == "algorithm" else list((record.cause or {}).get("actions", []))
        evidence = record.notes[0] if record.notes else "无"
        body_lines = [
            f"结论：{cause if cause != '无' else record.conclusion}",
            f"置信度：{record.confidence:.0%}",
            f"关键证据：{evidence}",
        ]
        if record.features.get("scene_conflict"):
            body_lines.append("实测运动状态与声明冲突，请核对窗口明细。")
        if actions:
            body_lines.append(f"建议：{'；'.join(actions)}")
        check_metrics = record.features.get("check_channel_metrics", {})
        check_lines = [_check_summary(record)]
        if isinstance(check_metrics, dict):
            for channel, metrics in check_metrics.items():
                if not isinstance(metrics, dict):
                    continue
                ratio = metrics.get("abnormal_ratio")
                if ratio is not None:
                    check_lines.append(f"{channel} 异常占比 {float(ratio):.1f}%")
        _populate_content(
            slide,
            (
                activity_names.get(record.activity, record.activity)
                if record.activity and record.activity != "other"
                else (record.scene_label or record.scene)
            ),
            "\n".join(body_lines),
            record.figure or "",
            subtitle_text=record.file,
            secondary_figure=record.secondary_figure or "",
            check_text="\n".join(check_lines),
            warnings=record.warnings,
        )
    conclusion_slide = _duplicate_slide(prs, content)
    cause_summary = _populate_summary(content, source_records)
    _populate_content(
        conclusion_slide,
        "综合结论",
        summary_text + "\n\n" + cause_summary,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output))
    return output


def _fast_report_records(
    check_report: Path, figure_dirs: Sequence[Path], output_dir: Path
) -> Tuple[List[AnalysisRecord], Path]:
    """仅使用既有 check CSV/PNG 生成报告，不执行跑库、评估或绘图。"""
    roots = [Path(item) for item in figure_dirs]
    candidates = [path for root in roots for path in root.rglob("*.png") if path.is_file()]
    prefix = re.compile(r"^\d+[_-]+")
    by_name: Dict[str, List[Path]] = {}
    for path in candidates:
        normalized = prefix.sub("", path.name)
        if normalized.lower().endswith(".png"):
            normalized = normalized[:-4]
        by_name.setdefault(normalized.lower(), []).append(path)
    records: List[AnalysisRecord] = []
    manifest_rows: List[Dict[str, str]] = []
    from health_tools.api.check_operation import read_check_report

    _, total, details = read_check_report(Path(check_report))
    for row in total or details:
        file_name = (row.get("文件相对路径") or row.get("文件名") or row.get("file") or "").strip()
        if not file_name:
            continue
        base = Path(file_name).name
        stem_keys = {
            base.lower(),
            file_name.replace("\\", "_").replace("/", "_").lower(),
        }
        stem_keys.update(f"{key}_time" for key in tuple(stem_keys))
        matches: List[Path] = []
        for key in stem_keys:
            matches.extend(by_name.get(key, []))
        unique_matches = list(dict.fromkeys(matches))
        primary = [path for path in unique_matches if not path.stem.lower().endswith("_time")]
        secondary = [path for path in unique_matches if path.stem.lower().endswith("_time")]
        figure = str(primary[0]) if len(primary) == 1 else None
        secondary_figure = str(secondary[0]) if len(secondary) == 1 else None
        reason = "" if figure else ("图片未匹配" if not unique_matches else "图片匹配歧义")
        record = AnalysisRecord(
            file=file_name,
            source=file_name,
            analysis_type=row.get("metric") or "hr",
            features={
                "check_status": row.get("总异常(结果)", "UNKNOWN"),
                "review_status": row.get("review_status"),
                **{k: row.get(k) for k in ("expected_hz", "detected_hz", "run_hz", "rate_source")},
            },
            conclusion="check 结果 " + str(row.get("总异常(结果)") or row.get("状态") or "UNKNOWN"),
            figure=figure,
            secondary_figure=secondary_figure,
            notes=[
                str(
                    row.get("reason")
                    or row.get("全部异常项")
                    or row.get("说明")
                    or row.get("总异常(说明)", "")
                    or row.get("result", "")
                    or ""
                )
            ],
            warnings=[str(row.get("结果", "") or row.get("result", "") or "")],
        )
        records.append(record)
        manifest_rows.append(
            {
                "file": file_name,
                "figure": figure or "",
                "secondary_figure": secondary_figure or "",
                "status": "ok" if figure else "skipped",
                "reason": reason,
            }
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest = output_dir / "fast_report_manifest.csv"
    with manifest.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["file", "figure", "secondary_figure", "status", "reason"],
        )
        writer.writeheader()
        writer.writerows(manifest_rows)
    return records, manifest


def write_fast_ppt(
    check_report: Path, figure_dirs: Sequence[Path], output: Path
) -> Tuple[Path, Path]:
    """仅使用既有 check CSV/PNG 生成报告，不执行跑库、评估或绘图。"""
    records, manifest = _fast_report_records(check_report, figure_dirs, output.parent)
    result = write_ppt(records, output, fast_mode=True)
    return result, manifest
