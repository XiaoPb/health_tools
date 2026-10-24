"""HRV 模板化 PPT 报告。

迁移自 ``scripts/utils/report_ppt.py``：基于模板「1_节标题」版式追加
结果简表、方法与配对记录页，并保留模板封面、页脚和结束页。
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Emu, Inches, Pt

from .models import HrvCriterion, HrvRecord, HrvSummary

C_TEXT = RGBColor(0x33, 0x33, 0x33)
C_DARK = RGBColor(0x1F, 0x4E, 0x78)
C_PASS = RGBColor(0x2E, 0x7D, 0x32)
C_FAIL = RGBColor(0xC0, 0x39, 0x2B)
FONT = "Microsoft YaHei"
LAYOUT_NAME = "1_节标题"


def set_run(run, size: float = 14, bold: bool = False, color: RGBColor = C_TEXT) -> None:
    font = run.font
    font.name = FONT
    font.size = Pt(size)
    font.bold = bold
    font.color.rgb = color
    run_properties = run._r.get_or_add_rPr()
    namespace = "{http://schemas.openxmlformats.org/drawingml/2006/main}ea"
    east_asian = run_properties.find(namespace)
    if east_asian is None:
        east_asian = run_properties.makeelement(namespace, {})
        run_properties.append(east_asian)
    east_asian.set("typeface", FONT)


def fill_placeholder(
    slide,
    index: int,
    lines: Sequence[Tuple[str, float, bool, RGBColor]],
    align=PP_ALIGN.LEFT,
) -> None:
    """向版式占位符写入多段紧凑文本，并去除模板的项目符号。"""
    from pptx.oxml.ns import qn

    placeholder = slide.placeholders[index]
    text_frame = placeholder.text_frame
    text_frame.word_wrap = True
    text_frame.clear()
    for line_index, (text, size, bold, color) in enumerate(lines):
        paragraph = text_frame.paragraphs[0] if line_index == 0 else text_frame.add_paragraph()
        paragraph.alignment = align
        paragraph.level = 0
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
        run = paragraph.add_run()
        run.text = text
        set_run(run, size=size, bold=bold, color=color)


def take_placeholder_box(slide, index: int):
    """取出占位符几何信息并从页面移除。"""
    placeholder = slide.placeholders[index]
    box = (placeholder.left, placeholder.top, placeholder.width, placeholder.height)
    placeholder._element.getparent().remove(placeholder._element)
    return box


def add_picture_contain(slide, image: Path, box) -> None:
    """在 box 内等比 contain 居中放图。"""
    left, top, box_width, box_height = box
    with Image.open(image) as picture:
        image_width, image_height = picture.size
    aspect = image_height / image_width if image_width else 1.0
    width = min(box_width, int(box_height / aspect)) if aspect else box_width
    height = int(width * aspect)
    slide.shapes.add_picture(
        str(image),
        left + (box_width - width) // 2,
        top + (box_height - height) // 2,
        width=Emu(width),
        height=Emu(height),
    )


def new_content_slide(prs):
    layout = None
    for candidate in prs.slide_masters[0].slide_layouts:
        if candidate.name == LAYOUT_NAME:
            layout = candidate
            break
    if layout is None:
        layout = prs.slides[1].slide_layout
    return prs.slides.add_slide(layout)


def move_new_slides_before_thanks(prs, count: int) -> None:
    """把追加的内容页移动到最后一页（结束页）之前。"""
    slide_ids = list(prs.slides._sldIdLst)
    if len(slide_ids) < count + 1:
        return
    new_elements = slide_ids[-count:]
    reference = slide_ids[len(slide_ids) - count - 1]
    for element in new_elements:
        prs.slides._sldIdLst.remove(element)
        reference.addprevious(element)


def add_table(
    slide,
    box,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    column_fractions: Optional[Sequence[float]] = None,
    header_size: float = 10.5,
    body_size: float = 10,
    row_height: float = 0.36,
) -> None:
    """在 box 内添加样式化表格；PASS/FAIL 单元格着色。"""
    left, top, box_width, _box_height = box
    fractions = list(column_fractions or [1.0 / len(headers)] * len(headers))
    widths = [Emu(int(box_width * fraction)) for fraction in fractions]
    height = int(Inches(row_height) * (len(rows) + 1))
    table = slide.shapes.add_table(len(rows) + 1, len(headers), left, top, box_width, height).table
    for index, width in enumerate(widths):
        table.columns[index].width = width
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
                set_run(run, size=header_size, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF))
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
                    set_run(run, size=body_size, bold=bold, color=color)


def pass_lines(summary: HrvSummary, size: float = 9.0) -> List[Tuple[str, float, bool, RGBColor]]:
    """总体达标状态文本行。"""
    lines: List[Tuple[str, float, bool, RGBColor]] = []
    for criterion in summary.criteria:
        count = summary.criterion_passed_count(criterion)
        ratio = (count / summary.total) if summary.total else 0.0
        passed = criterion.overall_passed(count, summary.total)
        lines.append(
            (
                f"{criterion.label}  {count}/{summary.total} ({ratio * 100:.0f}%)"
                f"  {'PASS' if passed else 'FAIL'}"
                f"  (需≥{criterion.pass_ratio * 100:.0f}%)",
                size,
                True,
                C_PASS if passed else C_FAIL,
            )
        )
    overall = summary.overall_pass
    lines.append(
        (
            f"总体：{'达标' if overall else '未达标'}",
            size + 0.5,
            True,
            C_PASS if overall else C_FAIL,
        )
    )
    return lines


def page_summary(
    prs,
    summary: HrvSummary,
    records: Sequence[HrvRecord],
    *,
    segment_beats: int,
    page_number: int,
    page_count: int,
    conclusion_lines: Optional[Sequence[Tuple[str, float, bool, RGBColor]]] = None,
) -> None:
    slide = new_content_slide(prs)
    title = "结果简表与达标状态"
    if page_count > 1:
        title += f"（{page_number}/{page_count}）"
    fill_placeholder(slide, 0, [(title, 20, True, C_DARK)])
    fill_placeholder(slide, 17, [("device vs Polar · 按文件口径 · 最终结果", 12, False, C_TEXT)])
    fill_placeholder(slide, 21, [("总体达标状态", 12, True, C_DARK)] + pass_lines(summary))
    fill_placeholder(
        slide,
        20,
        [
            ("说明", 13, True, C_DARK),
            ("指标为对齐后整组拼接序列的计算结果，Polar 为参考。", 10.5, False, C_TEXT),
            ("", 4, False, C_TEXT),
            (f"分段长度：{segment_beats} 拍/段", 10.5, False, C_TEXT),
            (f"记录数：{summary.total}", 10.5, False, C_TEXT),
        ],
    )
    box = take_placeholder_box(slide, 13)
    headers = ["文件", "MAE(ms)", "RMSSD_dev", "RMSSD_pol", "|dR|(ms)", "达标项", "综合"]
    rows = [
        [
            record.name,
            f"{record.mae1:.2f}",
            f"{record.rmd1:.2f}",
            f"{record.rmp1:.2f}",
            f"{record.dR1:.2f}",
            f"{sum(1 for value in record.criterion_pass.values() if value)}"
            f"/{len(record.criterion_pass)}",
            "PASS" if record.overall_pass else "FAIL",
        ]
        for record in records
    ]
    add_table(
        slide,
        box,
        headers,
        rows,
        column_fractions=(0.14, 0.16, 0.17, 0.17, 0.15, 0.10, 0.11),
    )
    tail = conclusion_lines or [
        (
            "结论：达标判定按文件口径统计，阈值和通过率来自 HRV 规则。",
            10.5,
            False,
            C_TEXT,
        )
    ]
    fill_placeholder(slide, 14, tail)


def page_method(
    prs,
    summary: HrvSummary,
    *,
    segment_beats: int,
    residual_ms: float,
) -> None:
    slide = new_content_slide(prs)
    fill_placeholder(slide, 0, [("方法与口径", 20, True, C_DARK)])
    fill_placeholder(slide, 17, [("分段对齐 + 指标计算", 12, False, C_TEXT)])
    fill_placeholder(slide, 21, [("达标标准", 12, True, C_DARK)] + pass_lines(summary))
    fill_placeholder(
        slide,
        20,
        [
            ("指标口径", 13, True, C_DARK),
            ("按文件：每对 device/polar 单独计算整组 MAE 与 |RMSSD差|。", 10.5, False, C_TEXT),
            ("", 4, False, C_TEXT),
            ("通过率", 13, True, C_DARK),
            ("满足阈值的文件数占总文件数比例需达到规则配置的 pass_ratio。", 10.5, False, C_TEXT),
        ],
    )
    fill_placeholder(
        slide,
        13,
        [
            ("处理流程", 15, True, C_DARK),
            ("① device 与 Polar 各自 interpolate 伪影清洗；", 13, False, C_TEXT),
            (f"② 按 {segment_beats} 拍/段做 DP 分段对齐（跨段连续性惩罚）；", 13, False, C_TEXT),
            ("③ 裁剪首尾不可对齐段；", 13, False, C_TEXT),
            (
                f"④ 剔除不一致拍（|device-polar|>{residual_ms:g}ms 为主判据，"
                "辅以漏拍/多拍/异位）；",
                13,
                False,
                C_TEXT,
            ),
            ("⑤ 拼接对齐序列，重算整组 MAE、RMSSD 与 |RMSSD差|。", 13, False, C_TEXT),
        ],
    )
    fill_placeholder(
        slide,
        14,
        [
            ("计算公式", 13, True, C_DARK),
            ("MAE = (1/N) · Σ |deviceᵢ − polarᵢ|", 12, False, C_TEXT),
            ("RMSSD = √[ (1/(N−1)) · Σ (RRᵢ₊₁ − RRᵢ)² ]", 12, False, C_TEXT),
            ("|RMSSD差| = | RMSSD_device − RMSSD_Polar |", 12, False, C_TEXT),
        ],
    )


def page_pair(
    prs,
    summary: HrvSummary,
    group: Sequence[HrvRecord],
    *,
    title: Optional[str] = None,
) -> None:
    slide = new_content_slide(prs)
    fill_placeholder(
        slide,
        0,
        [
            (
                title or " / ".join(record.name for record in group),
                20,
                True,
                C_DARK,
            )
        ],
    )
    fill_placeholder(slide, 17, [("剔除后 Device vs Polar 对照", 12, False, C_TEXT)])
    fill_placeholder(slide, 21, [("总体达标状态", 12, True, C_DARK)] + pass_lines(summary))

    def description(record: HrvRecord) -> List[Tuple[str, float, bool, RGBColor]]:
        passed = sum(1 for value in record.criterion_pass.values() if value)
        total = len(record.criterion_pass)
        return [
            (f"{record.name}（{record.category}）", 12, True, C_DARK),
            (f"MAE {record.mae1:.2f} ms", 10.5, False, C_TEXT),
            (f"RMSSD dev/pol：{record.rmd1:.2f} / {record.rmp1:.2f} ms", 10.5, False, C_TEXT),
            (
                f"|RMSSD差| {record.dR1:.2f} ms  ·  达标项 {passed}/{total}",
                10.5,
                True,
                C_PASS if record.overall_pass else C_FAIL,
            ),
            (
                f"综合：{'PASS' if record.overall_pass else 'FAIL'}",
                10,
                True,
                C_PASS if record.overall_pass else C_FAIL,
            ),
            ("", 3, False, C_TEXT),
        ]

    lines: List[Tuple[str, float, bool, RGBColor]] = []
    for record in group:
        lines.extend(description(record))
    fill_placeholder(slide, 20, lines)

    box_main = take_placeholder_box(slide, 13)
    box_sub = take_placeholder_box(slide, 14)
    images = [
        Path(record.figure) for record in group if record.figure and Path(record.figure).exists()
    ]
    if len(images) == 2:
        left, width = box_main[0], box_main[2]
        top, bottom = box_main[1], box_sub[1] + box_sub[3]
        gap = Inches(0.15)
        height = int((bottom - top - gap) // 2)
        add_picture_contain(slide, images[0], (left, top, width, height))
        add_picture_contain(slide, images[1], (left, top + height + gap, width, height))
    elif images:
        add_picture_contain(slide, images[0], box_main)


def fill_cover(prs, title: str, subtitle: str) -> None:
    cover = prs.slides[0]
    for placeholder in cover.placeholders:
        index = placeholder.placeholder_format.idx
        if index == 0:
            placeholder.text_frame.text = title
            for paragraph in placeholder.text_frame.paragraphs:
                for run in paragraph.runs:
                    set_run(run, size=30, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF))
        elif index == 15:
            placeholder.text_frame.text = subtitle


def _natural_key(value: str):
    parts = []
    for chunk in value.replace("-", "_").split("_"):
        if chunk.isdigit():
            parts.append((0, int(chunk)))
        else:
            parts.append((1, chunk))
    return parts


def group_records(records: Sequence[HrvRecord], size: int = 2) -> List[List[HrvRecord]]:
    """按名称后缀配对，例如 坐_1 与 躺_1 同页；无法配对时按顺序分页。"""
    if not records:
        return []
    if all("_" in record.name for record in records):
        buckets: dict = {}
        for record in records:
            key = record.name.split("_", 1)[1]
            buckets.setdefault(key, []).append(record)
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
    template_path: Optional[Path] = None,
    segment_beats: int = 50,
    residual_ms: float = 40,
    max_rows: int = 9,
) -> Path:
    """生成 HRV PPT，返回输出路径。"""
    if template_path is None:
        from importlib.resources import files

        template_path = Path(files("health_tools") / "templates" / "hrv_analysis_report.pptx")
    template_path = Path(template_path)
    if not template_path.exists():
        raise FileNotFoundError(f"缺少 HRV PPT 模板: {template_path}")
    prs = Presentation(str(template_path))
    fill_cover(prs, "PPI/HRV 分段对齐分析报告", "device vs Polar · 分段对齐 · 指标一致性评估")
    before = len(prs.slides._sldIdLst)
    pages = [
        summary.records[start : start + max_rows]
        for start in range(0, len(summary.records), max_rows)
    ] or [[]]
    for page_index, page_records in enumerate(pages):
        page_summary(
            prs,
            summary,
            page_records,
            segment_beats=segment_beats,
            page_number=page_index + 1,
            page_count=len(pages),
        )
    page_method(
        prs,
        summary,
        segment_beats=segment_beats,
        residual_ms=residual_ms,
    )
    for group in group_records(summary.records):
        page_pair(prs, summary, group)
    added = len(prs.slides._sldIdLst) - before
    # 模板自带的空白内容页不参与报告；新版式页已按需追加。
    if len(prs.slides) >= 3 and not prs.slides[1].shapes:
        slide_id = prs.slides._sldIdLst[1]
        prs.part.drop_rel(slide_id.rId)
        prs.slides._sldIdLst.remove(slide_id)
    move_new_slides_before_thanks(prs, added)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output))
    return output


def criteria_labels(criteria: Iterable[HrvCriterion]) -> List[str]:
    return [criterion.label for criterion in criteria]
