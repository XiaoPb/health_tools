"""规则生成器

提供基于扫描结果的规则辅助生成功能。
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


def generate_parse_rule_draft(scan_result: Dict, chip: str) -> Dict:
    """生成解析规则草稿

    Args:
        scan_result: 扫描结果（来自 init-rule scan）
        chip: 芯片型号

    Returns:
        规则草稿字典
    """
    draft = {
        "meta": {"chip": chip, "auto_generated": True},
        "columns": [],
        "questions": [],
    }

    # 推断列映射
    columns = scan_result.get("columns", [])
    for col in columns:
        col_name = col.get("name", "")
        col_lower = col_name.lower()

        # 推断列类型
        if any(kw in col_lower for kw in ["time", "timestamp", "秒"]):
            draft["columns"].append({"name": col_name, "role": "time", "unit": "s"})
        elif any(kw in col_lower for kw in ["spo2", "血氧"]):
            draft["columns"].append({"name": col_name, "role": "spo2"})
        elif any(kw in col_lower for kw in ["hr", "heartrate", "心率"]):
            draft["columns"].append({"name": col_name, "role": "hr"})
        elif any(kw in col_lower for kw in ["ref", "reference", "参考"]):
            draft["columns"].append({"name": col_name, "role": "reference"})
        else:
            # 未知列，添加问题
            draft["questions"].append(
                {
                    "column": col_name,
                    "question": f"列 '{col_name}' 的作用是？",
                    "options": ["spo2", "hr", "reference", "ignore"],
                }
            )

    return draft


def apply_answers(draft: Dict, answers: Dict) -> Dict:
    """应用用户答案到规则草稿

    Args:
        draft: 规则草稿
        answers: 用户答案字典

    Returns:
        完整的规则定义
    """
    rule = {"meta": draft["meta"], "columns": draft["columns"].copy()}

    # 应用答案
    for question in draft.get("questions", []):
        col_name = question["column"]
        answer = answers.get(col_name)

        if answer and answer != "ignore":
            rule["columns"].append({"name": col_name, "role": answer})

    return rule


def scan_raw_files(raw_dir: Path, sample_size: int = 5) -> Dict:
    """扫描原始文件并分析结构

    Args:
        raw_dir: 原始数据目录
        sample_size: 采样文件数

    Returns:
        扫描结果字典
    """
    import pandas as pd
    import chardet

    csv_files = list(raw_dir.glob("**/*.csv"))[:sample_size]

    if not csv_files:
        raise ValueError(f"No CSV files found in {raw_dir}")

    result = {"files_scanned": len(csv_files), "columns": [], "encodings": {}}

    column_counts: Dict[str, int] = {}

    for csv_file in csv_files:
        # 检测编码
        with open(csv_file, "rb") as f:
            raw_data = f.read(10000)
            detected = chardet.detect(raw_data)
            encoding = detected["encoding"] or "utf-8"

        result["encodings"][csv_file.name] = encoding

        try:
            df = pd.read_csv(csv_file, encoding=encoding, nrows=10)
            for col in df.columns:
                column_counts[col] = column_counts.get(col, 0) + 1
        except Exception as e:
            result.setdefault("errors", []).append(
                {"file": csv_file.name, "error": str(e)}
            )

    # 按出现频率排序
    result["columns"] = [
        {"name": col, "frequency": count}
        for col, count in sorted(column_counts.items(), key=lambda x: -x[1])
    ]

    return result


def save_draft(draft: Dict, output_path: Path, format: str = "yaml") -> None:
    """保存规则草稿

    Args:
        draft: 规则草稿
        output_path: 输出路径
        format: 输出格式（yaml 或 json）
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if format == "json":
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(draft, f, ensure_ascii=False, indent=2)
    else:
        with open(output_path, "w", encoding="utf-8") as f:
            yaml.dump(draft, f, allow_unicode=True, default_flow_style=False, indent=2)


def load_answers(answers_path: Path) -> Dict:
    """加载用户答案

    Args:
        answers_path: 答案文件路径（YAML 或 JSON）

    Returns:
        答案字典
    """
    with open(answers_path, encoding="utf-8") as f:
        if answers_path.suffix == ".json":
            return json.load(f)
        else:
            return yaml.safe_load(f)
