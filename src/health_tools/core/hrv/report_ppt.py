"""HRV 模板化 PPT 报告。

复用工具现有的 ``templates/analysis_report.pptx`` 和
``core.analysis.reporting`` 的页面/图片/文本辅助函数，不再单独维护模板。
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Sequence

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.enum.text import PP_ALIGN
from pptx.util import Emu, Inches, Pt

from health_tools.core.analysis import reporting as base
from health_tools.core.hrv.models import HrvRecord, HrvSummary

C_DARK = RGBColor(0x1F, 0x4E, 0x78)
C_TEXT = RGBColor(0x33, 0x33, 0x33)
C_PASS = RGBColor(0x2E, 0x7D, 0x32)
C_FAIL = RGBColor(0xC0, 0x39, 0x2B)
FONT = "微软雅黑"


def _set_run(run, size: float = 10.5, bold: bool = False, color: RGBColor = C_TEXT) -> None:
    run.font.name = FONT
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color


def add_table(
    slide,
    box,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    column_fractions: Sequence[float],
    row_height: float = 0.36,
    body_size: float = 9.5,
) -> None:
    left, top, width, _height = box
    table = slide.shapes.add_table(
        len(rows) + 1,
        len(headers),
        left,
        top,
        width,
        int(Inches(row_height) * (len(rows) + 1)),
    ).table
    for column, fraction in zip(table.columns, column_fractions):
        column.width = int(width * fraction)
    for row in table.rows:
        row.height = Inches(row_height)
    for column, header in enumerate(headers):
        cell = table.cell(0, column)
        cell.text = str(header)
        cell.fill.solid()
        cell.fill.fore_color.rgb = C_DARK
        for paragraph in cell.text_frame.paragraphs:
            paragraph.alignment = PP_ALIGN.CENTER
            for run in paragraph.runs:
                _set_run(run, size=body_size, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF))
    for row_index, row in enumerate(rows, start=1):
        for column, value in enumerate(row):
            cell = table.cell(row_index, column)
            cell.text = str(value)
            cell.fill.solid()
            cell.fill.fore_color.rgb = (
                RGBColor(0xF4, 0xF9, 0xFD) if row_index % 2 == 0 else RGBColor(0xFF, 0xFF, 0xFF)
            )
            color, bold = C_TEXT, False
            if value == "PASS":
                color, bold = C_PASS, True
            elif value == "FAIL":
                color, bold = C_FAIL, True
            for paragraph in cell.text_frame.paragraphs:
                paragraph.alignment = PP_ALIGN.CENTER
                for run in paragraph.runs:
                    _set_run(run, size=body_size, bold=bold, color=color)


def _pass_lines(summary: HrvSummary, size: float = 9.0) -> List[str]:
    lines: List[str] = []
    for criterion in summary.criteria:
        count = summary.criterion_passed_count(criterion)
        ratio = (count / summary.total) if summary.total else 0.0
        passed = criterion.overall_passed(count, summary.total)
        lines.append(
            f"{criterion.label}  {count}/{summary.total} ({ratio * 100:.0f}%)"
            f"  {'PASS' if passed else 'FAIL'}  (需≥{criterion.pass_ratio * 100:.0f}%)"
        )
    lines.append(f"总体：{'达标' if summary.overall_pass else '未达标'}")
    return lines


def _add_summary_page(
    prs,
    summary: HrvSummary,
    records: Sequence[HrvRecord],
    *,
    segment_beats: int,
    residual_ms: float,
    page_number: int,
    page_count: int,
) -> None:
    slide = base._add_slide_before_ending(prs, prs.slide_layouts[5])
    title = base._placeholder(slide, PP_PLACEHOLDER.TITLE)
    if title:
        text = "结果简表与达标状态"
        if page_count > 1:
            text += f"（{page_number}/{page_count}）"
        base._set_text(title, text)
    content = base._placeholder(slide, PP_PLACEHOLDER.OBJECT)
    if content:
        box = (content.left, content.top, content.width, content.height)
        content._element.getparent().remove(content._element)
    else:
        box = (Inches(0.7), Inches(1.8), Inches(11.9), Inches(4.2))
    headers = ["文件", "MAE(ms)", "RMSSD_dev", "RMSSD_pol", "|dR|(ms)", "达标项", "综合"]
    rows = [
        [
            record.name,
            f"{record.mae1:.2f}",
            f"{record.rmd1:.2f}",
            f"{record.rmp1:.2f}",
            f"{record.dR1:.2f}",
            f"{record.passed_count}/{len(record.criterion_pass)}",
            "PASS" if record.overall_pass else "FAIL",
        ]
        for record in records
    ]
    add_table(
        slide,
        box,
        headers,
        rows,
        column_fractions=(0.14, 0.15, 0.17, 0.17, 0.14, 0.10, 0.10),
    )
    note_lines = [
        f"对齐拍数口径；分段 {segment_beats} 拍/段；不一致拍剔除阈值 {residual_ms:g} ms。",
        *_pass_lines(summary),
    ]
    base._add_textbox(
        slide,
        note_lines,
        left=Inches(0.7),
        top=Inches(6.1),
        width=Inches(11.9),
        height=Inches(1.0),
        size=9.5,
    )


def _add_method_page(prs, summary: HrvSummary, *, segment_beats: int, residual_ms: float) -> None:
    slide = base._add_slide_before_ending(prs, prs.slide_layouts[5])
    title = base._placeholder(slide, PP_PLACEHOLDER.TITLE)
    if title:
        base._set_text(title, "方法与口径")
    for shape in list(slide.shapes):
        if shape.is_placeholder and shape.placeholder_format.type == PP_PLACEHOLDER.OBJECT:
            shape._element.getparent().remove(shape._element)
    lines = [
        "1. 输入：按 path_regex 发现 Device/Polar 文件，按命名捕获组配对；CSV/芯片/日志分别复用工具加载器。",
        "2. 清洗：两侧各自 interpolate 修复伪影，保持连拍结构，使 RMSSD 可比。",
        f"3. 对齐：按 {segment_beats} 拍/段做 DP 局部 lag 搜索，跨段连续性惩罚，并裁剪首尾不可对齐段。",
        f"4. 剔除：对齐后 |device-polar|>{residual_ms:g}ms 的配对视为不一致拍，两侧同步删除。",
        "5. 指标：MAE、RMSSD(device)、RMSSD(polar)、|RMSSD差|；通过率按满足标准的文件数/总文件数统计。",
        "6. 判定：单条记录全部标准满足为“达标”；整批每条标准达到各自 pass_ratio 为总体达标。",
    ]
    base._add_textbox(
        slide,
        lines,
        left=Inches(0.8),
        top=Inches(1.9),
        width=Inches(11.7),
        height=Inches(4.6),
        size=13,
    )
    base._add_textbox(
        slide,
        [*_pass_lines(summary)],
        left=Inches(0.8),
        top=Inches(6.2),
        width=Inches(11.7),
        height=Inches(0.8),
        size=9.5,
    )


def _pair_body(group: Sequence[HrvRecord]) -> str:
    lines: List[str] = []
    for record in group:
        passed = record.passed_count
        total = len(record.criterion_pass)
        lines.extend(
            [
                f"{record.name}（{record.category}）",
                f"MAE {record.mae1:.2f} ms · RMSSD dev/pol {record.rmd1:.2f}/{record.rmp1:.2f} ms",
                f"|RMSSD差| {record.dR1:.2f} ms · 达标项 {passed}/{total} · "
                f"{'PASS' if record.overall_pass else 'FAIL'}",
                "",
            ]
        )
    return "\n".join(lines).rstrip()


def _disable_bullets(shape) -> None:
    from pptx.oxml.ns import qn

    if shape is None or not shape.has_text_frame:
        return
    for paragraph in shape.text_frame.paragraphs:
        paragraph.line_spacing = 1
        paragraph.space_before = Pt(0)
        paragraph.space_after = Pt(0)
        properties = paragraph._p.get_or_add_pPr()
        for tag in ("a:buChar", "a:buAutoNum", "a:buBlip"):
            for element in properties.findall(qn(tag)):
                properties.remove(element)
        if properties.find(qn("a:buNone")) is None:
            properties.insert_element_before(
                properties.makeelement(qn("a:buNone"), {}),
                "a:tabLst",
                "a:defRPr",
                "a:extLst",
            )


def _add_picture_contain(slide, image: str, box) -> None:
    left, top, width, height = box
    with Image.open(image) as picture:
        image_width, image_height = picture.size
    aspect = image_height / image_width if image_width else 1.0
    target_width = min(width, int(height / aspect)) if aspect else width
    target_height = int(target_width * aspect)
    slide.shapes.add_picture(
        image,
        left + (width - target_width) // 2,
        top + (height - target_height) // 2,
        width=Emu(target_width),
        height=Emu(target_height),
    )


def _add_pair_page(prs, content, group: Sequence[HrvRecord]) -> None:
    slide = base._duplicate_slide(prs, content)
    title = base._placeholder(slide, PP_PLACEHOLDER.TITLE)
    if title:
        base._set_text(title, " / ".join(record.name for record in group))
    subtitle = base._filename_shape(slide)
    if subtitle:
        base._set_text(subtitle, "剔除后 Device vs Polar 对照")
    body = base._body_shape(slide)
    if body:
        base._set_compact_body_text(body, _pair_body(group))
        _disable_bullets(body)
    check_shape = base._check_shape(slide)
    if check_shape:
        check_shape._element.getparent().remove(check_shape._element)

    primary = base._primary_picture(slide)
    secondary = base._secondary_picture(slide)
    boxes = []
    for placeholder in (primary, secondary):
        if placeholder is not None:
            boxes.append(
                (
                    placeholder.left,
                    placeholder.top,
                    placeholder.width,
                    placeholder.height,
                )
            )
            placeholder._element.getparent().remove(placeholder._element)
    images = [record.figure for record in group if record.figure]
    if len(images) >= 2 and len(boxes) >= 2:
        top = boxes[0][1]
        bottom = boxes[1][1] + boxes[1][3]
        width = boxes[0][2]
        gap = Inches(0.12)
        height = int((bottom - top - gap) // 2)
        _add_picture_contain(slide, images[0], (boxes[0][0], top, width, height))
        _add_picture_contain(slide, images[1], (boxes[0][0], top + height + gap, width, height))
    elif images and boxes:
        _add_picture_contain(slide, images[0], boxes[0])


def _fill_cover(prs) -> None:
    cover = prs.slides[0]
    for shape in base._text_shapes(cover):
        if shape.is_placeholder and shape.placeholder_format.type == PP_PLACEHOLDER.TITLE:
            base._set_text(shape, "PPI/HRV 分段对齐分析报告")
        elif shape.is_placeholder:
            base._set_text(shape, "device vs Polar · 分段对齐 · 指标一致性评估")


def _replace_ending(prs) -> None:
    for shape in base._text_shapes(prs.slides[-1]):
        if "THANK" in shape.text.upper():
            base._replace_text_preserving_style(shape, "分析完成")


def _remove_template_content(prs) -> None:
    if len(prs.slides) < 3:
        return
    slide_id = prs.slides._sldIdLst[1]
    prs.part.drop_rel(slide_id.rId)
    prs.slides._sldIdLst.remove(slide_id)


def _natural_key(value: str):
    parts = []
    for chunk in value.replace("-", "_").split("_"):
        parts.append((0, int(chunk)) if chunk.isdigit() else (1, chunk))
    return parts


def group_records(records: Sequence[HrvRecord], size: int = 2) -> List[List[HrvRecord]]:
    """按名称后缀配对；无法配对时按顺序分页。"""
    if not records:
        return []
    if all("_" in record.name for record in records):
        buckets: dict = {}
        for record in records:
            buckets.setdefault(record.name.split("_", 1)[1], []).append(record)
        groups: List[List[HrvRecord]] = []
        for key in sorted(buckets, key=_natural_key):
            items = sorted(buckets[key], key=lambda record: _natural_key(record.name))
            for start in range(0, len(items), size):
                groups.append(items[start : start + size])
        return groups
    ordered = sorted(records, key=lambda record: _natural_key(record.name))
    return [ordered[start : start + size] for start in range(0, len(ordered), size)]


def generate_hrv_report(
    summary: HrvSummary,
    output: Path,
    *,
    segment_beats: int = 50,
    residual_ms: float = 40,
    max_rows: int = 9,
) -> Path:
    """用现有 analysis_report 模板生成 HRV PPT。"""
    from importlib.resources import files

    template = Path(files("health_tools") / "templates" / "analysis_report.pptx")
    prs = Presentation(str(template))
    _fill_cover(prs)
    _replace_ending(prs)
    content = prs.slides[1]
    pages = [
        summary.records[start : start + max_rows]
        for start in range(0, len(summary.records), max_rows)
    ] or [[]]
    for page_index, page_records in enumerate(pages):
        _add_summary_page(
            prs,
            summary,
            page_records,
            segment_beats=segment_beats,
            residual_ms=residual_ms,
            page_number=page_index + 1,
            page_count=len(pages),
        )
    _add_method_page(prs, summary, segment_beats=segment_beats, residual_ms=residual_ms)
    for group in group_records(summary.records):
        _add_pair_page(prs, content, group)
    _remove_template_content(prs)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output))
    return output
