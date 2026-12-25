"""离线血氧结果目录与跨版本样本键。"""

import re
from pathlib import Path

import pandas as pd


def discover_results(root: Path) -> dict[Path, Path]:
    """返回文件到版本目录的映射，保留根目录散落文件。"""
    if root.is_file():
        return {root: root.parent}
    files = sorted(root.rglob("*_result.csv"))
    folders = {path.relative_to(root).parts[0] for path in files if path.parent != root}
    single = "gh3036_data" in folders or any(path.parent == root for path in files)
    return {path: root if single else root / path.relative_to(root).parts[0] for path in files}


def read_result(path: Path, version_root: Path) -> pd.DataFrame:
    raw = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    raw = raw.loc[raw.apply(lambda row: any(cell.strip() for cell in row), axis=1)]
    if raw.empty or "fus_spo2" not in raw:
        raise ValueError("空表或缺列 fus_spo2")
    parts = path.relative_to(version_root).parts
    if "gh3036_data" in parts:
        parts = parts[parts.index("gh3036_data") + 1 :]
    key = "/".join(parts)
    group = parts[0] if len(parts) > 1 else "未分组"
    person = re.sub(r"^\d{4}_", "", path.name).split("_")[0]
    frame = pd.DataFrame(index=raw.index)
    frame["version"] = version_root.name
    frame["test_id"] = key
    frame["row_id"] = range(1, len(raw) + 1)
    frame["time"] = pd.to_numeric(raw.time, errors="raise") if "time" in raw else range(len(raw))
    frame["value"] = pd.to_numeric(raw.fus_spo2, errors="coerce")
    frame["ref"] = float("nan")
    for name in ("refSpO2", "ref_spo2", "REF_RESULT5"):
        if name in raw:
            frame["ref"] = pd.to_numeric(raw[name], errors="coerce")
            break
    if "fwSpO2" in raw:
        frame["fw_scaled"] = pd.to_numeric(raw.fwSpO2, errors="coerce") / 10000
    for name, fallback in (("person", person), ("scene", group), ("skin", group), ("hand", "")):
        frame[name] = raw[name] if name in raw else fallback
    return frame


def apply_union_denominators(summary: pd.DataFrame, frame: pd.DataFrame) -> None:
    """按测试并集计算跨版本出值率，保留实际输入测试数。"""
    summary["observed_tests"] = summary.total_tests
    for dimension in ("version", "scene", "person", "skin", "hand"):
        if dimension not in frame:
            continue
        rows = summary.dimension.eq(dimension)
        if dimension == "version":
            summary.loc[rows, "total_tests"] = frame.test_id.nunique()
        else:
            totals = frame.groupby(dimension, dropna=False).test_id.nunique()
            summary.loc[rows, "total_tests"] = summary.loc[rows, dimension].map(totals)
    summary["output_rate"] = summary.output_tests / summary.total_tests
    summary["missing_files"] = summary.total_tests - summary.observed_tests
