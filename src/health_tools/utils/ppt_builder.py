"""PPT 报告生成器

提供基于模板的 PowerPoint 报告生成功能。
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from pptx import Presentation
from pptx.util import Inches, Pt


class PPTBuilder:
    """PPT 构建器"""

    def __init__(self, template_path: Optional[Path] = None):
        """初始化

        Args:
            template_path: 模板文件路径，None 时使用空白演示文稿
        """
        if template_path and template_path.exists():
            self.prs = Presentation(str(template_path))
        else:
            self.prs = Presentation()

    def add_title_slide(self, title: str, subtitle: str = "") -> None:
        """添加标题页

        Args:
            title: 标题
            subtitle: 副标题
        """
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[0])
        slide.shapes.title.text = title
        if subtitle and len(slide.placeholders) > 1:
            slide.placeholders[1].text = subtitle

    def add_content_slide(self, title: str, content: List[str]) -> None:
        """添加内容页

        Args:
            title: 页面标题
            content: 内容列表（每项为一个要点）
        """
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[1])
        slide.shapes.title.text = title

        text_frame = slide.placeholders[1].text_frame
        text_frame.clear()

        for item in content:
            p = text_frame.add_paragraph()
            p.text = item
            p.level = 0

    def add_table_slide(
        self, title: str, headers: List[str], rows: List[List[str]]
    ) -> None:
        """添加表格页

        Args:
            title: 页面标题
            headers: 表头
            rows: 数据行
        """
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[5])
        slide.shapes.title.text = title

        # 计算表格大小
        num_rows = len(rows) + 1  # +1 for header
        num_cols = len(headers)

        # 添加表格
        left = Inches(1)
        top = Inches(2)
        width = Inches(8)
        height = Inches(4)

        table = slide.shapes.add_table(
            num_rows, num_cols, left, top, width, height
        ).table

        # 设置表头
        for col_idx, header in enumerate(headers):
            cell = table.cell(0, col_idx)
            cell.text = header
            # 加粗表头
            for paragraph in cell.text_frame.paragraphs:
                for run in paragraph.runs:
                    run.font.bold = True

        # 填充数据
        for row_idx, row in enumerate(rows, start=1):
            for col_idx, value in enumerate(row):
                table.cell(row_idx, col_idx).text = str(value)

    def add_image_slide(self, title: str, image_path: Path) -> None:
        """添加图片页

        Args:
            title: 页面标题
            image_path: 图片路径
        """
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[5])
        slide.shapes.title.text = title

        if image_path.exists():
            left = Inches(1)
            top = Inches(2)
            slide.shapes.add_picture(str(image_path), left, top, height=Inches(4.5))

    def save(self, output_path: Path) -> None:
        """保存演示文稿

        Args:
            output_path: 输出路径
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)
        self.prs.save(str(output_path))


def generate_metrics_report(
    stats: Dict[str, Any], output_path: Path, template_path: Optional[Path] = None
) -> None:
    """生成统计报告 PPT

    Args:
        stats: 统计结果字典
        output_path: 输出路径
        template_path: 模板路径
    """
    builder = PPTBuilder(template_path)

    # 标题页
    project_name = stats.get("project", {}).get("name", "数据分析报告")
    builder.add_title_slide(project_name, f"生成时间: {stats.get('timestamp', '')}")

    # 概览页
    overview = [
        f"芯片: {stats.get('project', {}).get('chip', 'N/A')}",
        f"版本数: {stats.get('summary', {}).get('version_count', 0)}",
        f"总样本数: {stats.get('summary', {}).get('total_samples', 0)}",
        f"有效样本数: {stats.get('summary', {}).get('valid_samples', 0)}",
    ]
    builder.add_content_slide("项目概览", overview)

    # 版本对比表
    versions = stats.get("versions", [])
    if versions:
        headers = ["版本", "样本数", "准确度", "平均误差"]
        rows = []
        for ver in versions:
            rows.append(
                [
                    ver.get("name", ""),
                    str(ver.get("sample_count", 0)),
                    f"{ver.get('accuracy', 0):.2%}",
                    f"{ver.get('mean_error', 0):.2f}",
                ]
            )
        builder.add_table_slide("版本对比", headers, rows)

    # 保存
    builder.save(output_path)
