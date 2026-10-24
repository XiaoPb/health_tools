"""HRV 结果 xlsx 导出。

迁移自 ``scripts/utils/report_xlsx.py``，保留简表 / 详细 / 说明三个 sheet，
并让达标列随规则中的 criteria 动态生成。
"""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .models import HrvSummary


def style_header_cells(worksheet, row: int = 1, start_col: int = 1, end_col=None) -> None:
    """蓝底白字表头样式。"""
    if end_col is None:
        end_col = worksheet.max_column
    fill = PatternFill("solid", fgColor="1F4E78")
    font = Font(bold=True, color="FFFFFF")
    alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for column in range(start_col, end_col + 1):
        cell = worksheet.cell(row=row, column=column)
        cell.fill = fill
        cell.font = font
        cell.alignment = alignment


def export_hrv_xlsx(summary: HrvSummary, path: Path) -> Path:
    """生成 HRV 分析工作簿，返回输出路径。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    light_fill = PatternFill("solid", fgColor="F4F9FD")
    fail_fill = PatternFill("solid", fgColor="FDE9E7")
    pass_font = Font(color="006100", bold=True)
    fail_font = Font(color="9C0006", bold=True)
    wrap = Alignment(vertical="center", wrap_text=True)
    workbook = Workbook()

    criteria = summary.criteria
    brief = workbook.create_sheet("简表", 0)
    brief_headers = [
        "文件",
        "分类",
        "对齐拍数",
        "剔除点数",
        "MAE (ms)",
        "RMSSD_dev (ms)",
        "RMSSD_polar (ms)",
        "|RMSSD差| (ms)",
        *[criterion.label for criterion in criteria],
        "综合",
    ]
    brief.append(brief_headers)
    style_header_cells(brief, 1, 1, len(brief_headers))
    brief.freeze_panes = "A2"
    for row_index, record in enumerate(summary.records, start=2):
        values = [
            record.name,
            record.category,
            record.n,
            record.n_art,
            round(record.mae1, 2),
            round(record.rmd1, 2),
            round(record.rmp1, 2),
            round(record.dR1, 2),
            *[
                "PASS" if record.criterion_pass.get(criterion.label) else "FAIL"
                for criterion in criteria
            ],
            "PASS" if record.overall_pass else "FAIL",
        ]
        brief.append(values)
        if row_index % 2 == 0:
            for column in range(1, len(brief_headers) + 1):
                brief.cell(row_index, column).fill = light_fill
        for column in (5, 6, 7, 8):
            brief.cell(row_index, column).number_format = "0.00"
        for column in range(9, len(brief_headers) + 1):
            cell = brief.cell(row_index, column)
            cell.font = pass_font if cell.value == "PASS" else fail_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            if cell.value == "FAIL":
                cell.fill = fail_fill
    widths = [12, 8, 10, 10, 11, 15, 15, 15]
    widths.extend(16 for _ in criteria)
    widths.append(9)
    for index, width in enumerate(widths, start=1):
        brief.column_dimensions[get_column_letter(index)].width = width

    detail = workbook.create_sheet("详细")
    detail_headers = [
        "文件",
        "分类",
        "剔除占比",
        "MAE剔前",
        "MAE剔后",
        "RMSSD_dev剔前",
        "RMSSD_dev剔后",
        "RMSSD_polar剔前",
        "RMSSD_polar剔后",
        "|dR|剔前",
        "|dR|剔后",
        "段数",
        "裁剪",
        "设备来源",
        "Polar来源",
        "警告",
    ]
    detail.append(detail_headers)
    style_header_cells(detail, 1, 1, len(detail_headers))
    detail.freeze_panes = "A2"
    for row_index, record in enumerate(summary.records, start=2):
        detail.append(
            [
                record.name,
                record.category,
                round(record.n_art / record.n, 4) if record.n else 0,
                round(record.mae0, 2),
                round(record.mae1, 2),
                round(record.rmd0, 2),
                round(record.rmd1, 2),
                round(record.rmp0, 2),
                round(record.rmp1, 2),
                round(record.dR0, 2),
                round(record.dR1, 2),
                record.n_segments,
                record.trimmed,
                record.device_source,
                record.polar_source,
                "；".join(record.warnings),
            ]
        )
        if row_index % 2 == 0:
            for column in range(1, len(detail_headers) + 1):
                detail.cell(row_index, column).fill = light_fill
        detail.cell(row_index, 3).number_format = "0.0%"
        for column in range(4, 12):
            detail.cell(row_index, column).number_format = "0.00"
    detail_widths = [12, 8, 10, 10, 10, 14, 14, 15, 15, 10, 10, 8, 8, 22, 22, 30]
    for index, width in enumerate(detail_widths, start=1):
        detail.column_dimensions[get_column_letter(index)].width = width

    notes = workbook.create_sheet("说明")
    method_rows = [
        ["项目", "说明"],
        [
            "输入口径",
            f"按规则声明读取；共 {len(summary.records)} 条记录"
            + (f"，跳过 {len(summary.skipped)} 条" if summary.skipped else ""),
        ],
        [
            "分段对齐",
            "Device 与 Polar 各自 interpolate 清洗后，按固定拍数分段搜索局部 lag，"
            "跨段用连续性惩罚 λ·|Δlag| 平滑，并裁剪首尾不可对齐段。",
        ],
        [
            "伪影剔除",
            "对齐后主判据 |device-polar|>阈值（两设备不一致拍）；辅以漏拍、多拍和异位。"
            "命中位置两侧同步删位，保持逐拍配对。",
        ],
        [
            "指标口径",
            "简表为剔除真伪影后的最终结果；详细表同时给出剔前/剔后指标。"
            "RMSSD 差 = RMSSD(device) - RMSSD(polar)。",
        ],
    ]
    for criterion in criteria:
        method_rows.append(
            [
                "达标标准",
                f"{criterion.label}：通过率 ≥ {criterion.pass_ratio * 100:.0f}%"
                f"（{summary.criterion_passed_count(criterion)}/{summary.total}）",
            ]
        )
    if summary.skipped:
        method_rows.append(
            [
                "跳过记录",
                "；".join(
                    f"{item.get('name', '')}: {item.get('reason', '')}" for item in summary.skipped
                ),
            ]
        )
    for row in method_rows:
        notes.append(row)
    style_header_cells(notes, 1, 1, 2)
    notes.freeze_panes = "A2"
    notes.column_dimensions["A"].width = 18
    notes.column_dimensions["B"].width = 100
    for row in notes.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = wrap

    if "Sheet" in workbook.sheetnames:
        workbook.remove(workbook["Sheet"])
    workbook.save(path)
    return path
