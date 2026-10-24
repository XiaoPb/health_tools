"""HRV xlsx、PPT 与 Markdown 报告测试。"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from health_tools.core.hrv.models import HrvCriterion, HrvRecord, HrvSummary
from health_tools.core.hrv.report_md import write_hrv_markdown
from health_tools.core.hrv.report_ppt import generate_hrv_report
from health_tools.core.hrv.report_xlsx import export_hrv_xlsx


def _record(name: str, *, d_r: float, passed: bool, figure: Path) -> HrvRecord:
    criteria = {
        "MAE<15ms": True,
        "|RMSSD差|≤6ms": passed,
    }
    return HrvRecord(
        name=name,
        category=name.split("_", 1)[0],
        device_source=f"{name}/device.csv",
        polar_source=f"{name}/polar.csv",
        n=200,
        n_art=2,
        mae0=6.0,
        mae1=4.0,
        rmd0=40.0,
        rmp0=38.0,
        rmd1=39.0,
        rmp1=38.0,
        dR0=2.0,
        dR1=d_r,
        trimmed=0,
        n_segments=4,
        criterion_pass=criteria,
        overall_pass=passed,
        figure=str(figure),
        marked_figure=str(figure),
    )


def _summary(tmp_path: Path) -> HrvSummary:
    image = tmp_path / "figure.png"
    Image.new("RGB", (640, 240), "white").save(image)
    criteria = [
        HrvCriterion(metric="mae", op="<", threshold=15),
        HrvCriterion(metric="abs_rmssd_diff", op="<=", threshold=6, pass_ratio=0.9),
    ]
    records = [
        _record("坐_1", d_r=2.0, passed=True, figure=image),
        _record("躺_1", d_r=4.0, passed=True, figure=image),
    ]
    return HrvSummary(records=records, criteria=criteria, source=str(tmp_path))


def test_export_hrv_xlsx_has_summary_detail_and_notes(tmp_path: Path, monkeypatch):
    summary = _summary(tmp_path)
    target = tmp_path / "hrv_result.xlsx"

    path = export_hrv_xlsx(summary, target)

    from openpyxl import load_workbook

    workbook = load_workbook(path)
    assert workbook.sheetnames == ["简表", "详细", "说明"]
    brief = workbook["简表"]
    headers = [cell.value for cell in brief[1]]
    assert "MAE (ms)" in headers
    assert "MAE<15ms" in headers
    assert "|RMSSD差|≤6ms" in headers
    assert brief.max_row == 3
    assert brief.cell(2, headers.index("综合")).value == "PASS"
    notes = workbook["说明"]
    note_text = "\n".join(str(cell.value or "") for row in notes.iter_rows() for cell in row)
    assert "90%" in note_text
    assert "MAE<15ms" in note_text


def test_generate_hrv_ppt_contains_summary_method_and_pair_pages(tmp_path: Path):
    summary = _summary(tmp_path)
    target = tmp_path / "analysis_report.pptx"

    path = generate_hrv_report(summary, target)

    from pptx import Presentation

    deck = Presentation(str(path))
    slide_text = [
        "\n".join(
            getattr(shape, "text", "")
            for shape in slide.shapes
            if getattr(shape, "has_text_frame", False)
        )
        for slide in deck.slides
    ]
    assert any("PPI/HRV 分段对齐分析报告" in text for text in slide_text)
    summary_slides = [text for text in slide_text if "结果简表与达标状态" in text]
    assert summary_slides
    assert "MAE<15ms" in summary_slides[0]
    assert any("方法与口径" in text for text in slide_text)
    pair_slides = [text for text in slide_text if "坐_1 / 躺_1" in text]
    assert pair_slides
    assert "RMSSD dev/pol" in pair_slides[0]
    assert any("THANK" in text.upper() for text in slide_text)
    # 模板自带的空白内容页不应出现在最终报告里。
    assert all(
        text.strip() or any(shape.has_table for shape in slide.shapes)
        for text, slide in zip(slide_text, deck.slides)
    )


def test_generate_hrv_ppt_missing_template_raises(tmp_path: Path):
    summary = _summary(tmp_path)

    with pytest.raises(FileNotFoundError, match="缺少 HRV PPT 模板"):
        generate_hrv_report(
            summary, tmp_path / "report.pptx", template_path=tmp_path / "missing.pptx"
        )


def test_write_hrv_markdown_contains_status_and_skipped(tmp_path: Path):
    summary = _summary(tmp_path)
    summary.skipped.append({"name": "坐_2", "reason": "数据不足"})

    path = write_hrv_markdown(summary, tmp_path / "analysis_report.md")

    content = path.read_text(encoding="utf-8")
    assert "PPI/HRV 分段对齐分析报告" in content
    assert "总体结论：达标" in content
    assert "坐_1" in content
    assert "数据不足" in content
    assert "|RMSSD差|≤6ms" in content
