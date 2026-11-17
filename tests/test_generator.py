"""测试规则生成器"""

from pathlib import Path

import pytest

from health_tools.rules.generator import (
    apply_answers,
    generate_parse_rule_draft,
    scan_raw_files,
)


@pytest.fixture
def sample_csv_dir(tmp_path):
    """创建测试 CSV 文件"""
    csv_dir = tmp_path / "raw_data"
    csv_dir.mkdir()

    # 文件 1
    (csv_dir / "sample1.csv").write_text(
        """Time,SpO2,HR,Reference
0,95,70,96
1,96,72,96
2,96,73,96
"""
    )

    # 文件 2
    (csv_dir / "sample2.csv").write_text(
        """Time,SpO2,HR,Reference
0,94,68,95
1,95,69,95
"""
    )

    return csv_dir


def test_scan_raw_files(sample_csv_dir):
    """测试扫描原始文件"""
    result = scan_raw_files(sample_csv_dir, sample_size=5)

    assert result["files_scanned"] == 2
    assert len(result["columns"]) == 4

    # 检查列频率
    column_names = [col["name"] for col in result["columns"]]
    assert "Time" in column_names
    assert "SpO2" in column_names
    assert "HR" in column_names
    assert "Reference" in column_names

    # 所有列应该在两个文件中都出现
    for col in result["columns"]:
        assert col["frequency"] == 2


def test_scan_empty_directory(tmp_path):
    """测试扫描空目录"""
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()

    with pytest.raises(ValueError, match="No CSV files found"):
        scan_raw_files(empty_dir)


def test_generate_parse_rule_draft():
    """测试生成规则草稿"""
    scan_result = {
        "files_scanned": 2,
        "columns": [
            {"name": "Time", "frequency": 2},
            {"name": "SpO2", "frequency": 2},
            {"name": "HR", "frequency": 2},
            {"name": "Reference", "frequency": 2},
            {"name": "UnknownCol", "frequency": 1},
        ],
    }

    draft = generate_parse_rule_draft(scan_result, "gh3036")

    # 检查元数据
    assert draft["meta"]["chip"] == "gh3036"
    assert draft["meta"]["auto_generated"] is True

    # 检查自动推断的列
    column_names = [col["name"] for col in draft["columns"]]
    assert "Time" in column_names
    assert "SpO2" in column_names
    assert "HR" in column_names
    assert "Reference" in column_names

    # 检查角色推断
    time_col = next(col for col in draft["columns"] if col["name"] == "Time")
    assert time_col["role"] == "time"

    spo2_col = next(col for col in draft["columns"] if col["name"] == "SpO2")
    assert spo2_col["role"] == "spo2"

    hr_col = next(col for col in draft["columns"] if col["name"] == "HR")
    assert hr_col["role"] == "hr"

    ref_col = next(col for col in draft["columns"] if col["name"] == "Reference")
    assert ref_col["role"] == "reference"

    # 检查问题列表
    assert len(draft["questions"]) == 1
    assert draft["questions"][0]["column"] == "UnknownCol"
    assert "spo2" in draft["questions"][0]["options"]


def test_apply_answers():
    """测试应用用户答案"""
    draft = {
        "meta": {"chip": "gh3036", "auto_generated": True},
        "columns": [
            {"name": "Time", "role": "time"},
            {"name": "SpO2", "role": "spo2"},
        ],
        "questions": [
            {"column": "Col1", "question": "...", "options": ["spo2", "hr", "ignore"]},
            {"column": "Col2", "question": "...", "options": ["spo2", "hr", "ignore"]},
        ],
    }

    answers = {"Col1": "hr", "Col2": "ignore"}

    rule = apply_answers(draft, answers)

    # 检查元数据保留
    assert rule["meta"]["chip"] == "gh3036"

    # 检查原有列保留
    column_names = [col["name"] for col in rule["columns"]]
    assert "Time" in column_names
    assert "SpO2" in column_names

    # 检查新增列
    assert "Col1" in column_names
    col1 = next(col for col in rule["columns"] if col["name"] == "Col1")
    assert col1["role"] == "hr"

    # ignore 的列不应添加
    assert "Col2" not in column_names


def test_auto_inference_chinese_columns():
    """测试中文列名的自动推断"""
    scan_result = {
        "files_scanned": 1,
        "columns": [
            {"name": "时间秒", "frequency": 1},
            {"name": "血氧值", "frequency": 1},
            {"name": "心率bpm", "frequency": 1},
            {"name": "参考数据", "frequency": 1},
        ],
    }

    draft = generate_parse_rule_draft(scan_result, "gh3220")

    # 检查中文列名推断（包含关键词即可）
    columns_dict = {col["name"]: col["role"] for col in draft["columns"]}
    
    # 检查是否至少推断出一些列
    assert len(columns_dict) > 0
    # 验证包含关键词的列被正确推断
    for name, role in columns_dict.items():
        if "时间" in name or "秒" in name:
            assert role == "time"
        elif "血氧" in name:
            assert role == "spo2"
        elif "心率" in name:
            assert role == "hr"
        elif "参考" in name:
            assert role == "reference"


def test_mixed_case_inference():
    """测试混合大小写的列名推断"""
    scan_result = {
        "files_scanned": 1,
        "columns": [
            {"name": "TIMESTAMP", "frequency": 1},
            {"name": "spo2_value", "frequency": 1},
            {"name": "HeartRate", "frequency": 1},
        ],
    }

    draft = generate_parse_rule_draft(scan_result, "gh3036")

    columns_dict = {col["name"]: col["role"] for col in draft["columns"]}
    assert columns_dict.get("TIMESTAMP") == "time"
    assert columns_dict.get("spo2_value") == "spo2"
    assert columns_dict.get("HeartRate") == "hr"
