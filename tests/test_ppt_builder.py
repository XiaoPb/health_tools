"""测试 PPT 报告生成器"""

from pathlib import Path

import pytest

from health_tools.utils.ppt_builder import PPTBuilder, generate_metrics_report


@pytest.fixture
def tmp_ppt(tmp_path):
    """临时 PPT 文件路径"""
    return tmp_path / "test_report.pptx"


def test_create_empty_presentation(tmp_ppt):
    """测试创建空白演示文稿"""
    builder = PPTBuilder()
    builder.save(tmp_ppt)

    assert tmp_ppt.exists()


def test_add_title_slide(tmp_ppt):
    """测试添加标题页"""
    builder = PPTBuilder()
    builder.add_title_slide("测试报告", "生成时间: 2025-01-17")
    builder.save(tmp_ppt)

    assert tmp_ppt.exists()
    # 基础验证：文件大小应该大于空白文档
    assert tmp_ppt.stat().st_size > 10000


def test_add_content_slide(tmp_ppt):
    """测试添加内容页"""
    builder = PPTBuilder()
    builder.add_content_slide("项目概览", ["芯片: GH3036", "版本数: 3", "总样本数: 150"])
    builder.save(tmp_ppt)

    assert tmp_ppt.exists()


def test_add_table_slide(tmp_ppt):
    """测试添加表格页"""
    builder = PPTBuilder()
    headers = ["版本", "样本数", "MAE", "准确度"]
    rows = [
        ["v1", "50", "2.3", "85%"],
        ["v2", "50", "3.1", "78%"],
        ["v3", "50", "2.8", "82%"],
    ]
    builder.add_table_slide("版本对比", headers, rows)
    builder.save(tmp_ppt)

    assert tmp_ppt.exists()


def test_add_image_slide(tmp_ppt, tmp_path):
    """测试添加图片页"""
    # 创建测试图片（1x1 像素 PNG）
    image_path = tmp_path / "test_image.png"
    # 最小有效 PNG
    png_data = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\x00\x01"
        b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    image_path.write_bytes(png_data)

    builder = PPTBuilder()
    builder.add_image_slide("数据分布", image_path)
    builder.save(tmp_ppt)

    assert tmp_ppt.exists()


def test_multiple_slides(tmp_ppt):
    """测试添加多页幻灯片"""
    builder = PPTBuilder()
    builder.add_title_slide("测试报告", "副标题")
    builder.add_content_slide("概览", ["内容1", "内容2"])
    builder.add_table_slide("数据", ["列1", "列2"], [["a", "b"], ["c", "d"]])
    builder.save(tmp_ppt)

    assert tmp_ppt.exists()
    # 多页应该比单页大
    assert tmp_ppt.stat().st_size > 20000


def test_generate_metrics_report(tmp_ppt):
    """测试生成统计报告"""
    stats = {
        "timestamp": "2025-01-17 15:00:00",
        "project": {"name": "测试项目", "chip": "gh3036"},
        "summary": {
            "version_count": 3,
            "total_samples": 150,
            "valid_samples": 145,
        },
        "versions": [
            {
                "name": "v1",
                "sample_count": 50,
                "accuracy": 0.85,
                "mean_error": 2.3,
            },
            {
                "name": "v2",
                "sample_count": 48,
                "accuracy": 0.78,
                "mean_error": 3.1,
            },
            {
                "name": "v3",
                "sample_count": 47,
                "accuracy": 0.82,
                "mean_error": 2.8,
            },
        ],
    }

    generate_metrics_report(stats, tmp_ppt)

    assert tmp_ppt.exists()
    # 应该包含标题页、概览页和表格页
    assert tmp_ppt.stat().st_size > 15000


def test_builder_with_template(tmp_path, tmp_ppt):
    """测试使用模板创建 PPT"""
    # 创建一个简单模板（空白 PPT）
    template_path = tmp_path / "template.pptx"
    builder = PPTBuilder()
    builder.save(template_path)

    # 使用模板创建新 PPT
    builder2 = PPTBuilder(template_path=template_path)
    builder2.add_title_slide("使用模板", "测试")
    builder2.save(tmp_ppt)

    assert tmp_ppt.exists()


def test_add_image_nonexistent_file(tmp_ppt, tmp_path):
    """测试添加不存在的图片"""
    builder = PPTBuilder()
    nonexistent = tmp_path / "nonexistent.png"

    # 添加不存在的图片应该不会崩溃（只是跳过）
    builder.add_image_slide("图片测试", nonexistent)
    builder.save(tmp_ppt)

    assert tmp_ppt.exists()


def test_empty_table(tmp_ppt):
    """测试空表格"""
    builder = PPTBuilder()
    builder.add_table_slide("空表", ["Header"], [])
    builder.save(tmp_ppt)

    assert tmp_ppt.exists()


def test_chinese_content(tmp_ppt):
    """测试中文内容"""
    builder = PPTBuilder()
    builder.add_title_slide("中文标题", "中文副标题")
    builder.add_content_slide("中文内容", ["第一项", "第二项", "第三项"])
    builder.add_table_slide("中文表格", ["列一", "列二"], [["数据1", "数据2"]])
    builder.save(tmp_ppt)

    assert tmp_ppt.exists()


def test_save_creates_parent_directory(tmp_path):
    """测试保存时创建父目录"""
    nested_path = tmp_path / "reports" / "2025" / "report.pptx"

    builder = PPTBuilder()
    builder.add_title_slide("测试", "")
    builder.save(nested_path)

    assert nested_path.exists()
    assert nested_path.parent.exists()
