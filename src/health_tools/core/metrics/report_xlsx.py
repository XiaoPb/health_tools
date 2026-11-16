"""增强统计引擎 - Excel 报表"""

from pathlib import Path
from typing import Any, Dict, List

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils.dataframe import dataframe_to_rows


def save_metrics_xlsx(results: Dict[str, Any], output_path: Path) -> None:
    """保存指标到 Excel

    Args:
        results: 指标结果字典
        output_path: 输出路径
    """
    wb = Workbook()
    wb.remove(wb.active)  # 移除默认 sheet

    # 概览页
    ws_summary = wb.create_sheet("概览")
    _write_summary(ws_summary, results)

    # 详细指标页
    if "groups" in results:
        for group_name, group_results in results["groups"].items():
            ws = wb.create_sheet(str(group_name))
            _write_metrics(ws, group_results)

    # 保存
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))


def _write_summary(ws, results: Dict) -> None:
    """写入概览页"""
    # 标题
    ws["A1"] = "增强统计报告"
    ws["A1"].font = Font(bold=True, size=14)

    # 基本信息
    row = 3
    ws[f"A{row}"] = "生成时间"
    ws[f"B{row}"] = results.get("timestamp", "")
    row += 1

    ws[f"A{row}"] = "数据集"
    ws[f"B{row}"] = results.get("dataset", "")
    row += 1

    ws[f"A{row}"] = "组数"
    ws[f"B{row}"] = len(results.get("groups", {}))
    row += 2

    # 组列表
    ws[f"A{row}"] = "组名"
    ws[f"B{row}"] = "样本数"
    ws[f"A{row}"].font = Font(bold=True)
    ws[f"B{row}"].font = Font(bold=True)
    row += 1

    for group_name, group_results in results.get("groups", {}).items():
        ws[f"A{row}"] = str(group_name)
        ws[f"B{row}"] = group_results.get("sample_count", 0)
        row += 1


def _write_metrics(ws, metrics: Dict) -> None:
    """写入指标页"""
    # 标题
    ws["A1"] = "指标详情"
    ws["A1"].font = Font(bold=True, size=12)

    # 表头
    ws["A3"] = "指标名称"
    ws["B3"] = "值"
    for cell in ["A3", "B3"]:
        ws[cell].font = Font(bold=True)
        ws[cell].fill = PatternFill(start_color="CCCCCC", fill_type="solid")

    # 数据
    row = 4
    for metric_name, value in metrics.items():
        if metric_name == "sample_count":
            continue
        ws[f"A{row}"] = metric_name
        if isinstance(value, float):
            ws[f"B{row}"] = round(value, 4)
        else:
            ws[f"B{row}"] = value
        row += 1

    # 调整列宽
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 15
