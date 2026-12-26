"""数据质量检查公共 API。"""

from __future__ import annotations

import csv
import gc
import math
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union, cast

import numpy as np
import pandas as pd
from openpyxl import load_workbook  # type: ignore[import-untyped]

from health_tools.api.check_evidence import (
    digest,
    metric_label,
    save_summary,
    summarize,
)
from health_tools.api.context import ExecutionContext
from health_tools.api.errors import RequestValidationError
from health_tools.api.models import (
    BatchResult,
    CheckAccuracyResult,
    CheckRequest,
    CheckResult,
    ItemResult,
    ItemStatus,
    ProgressEvent,
)
from health_tools.api.operations import _batch, _context, _load_rule, _require_path
from health_tools.core.check_sampling import rate_evidence
from health_tools.models.rules import normalize_check_issue_priority
from health_tools.utils.accuracy import resolve_accuracy_methods
from health_tools.utils.errors import (
    REASON_PROCESS_FAILED,
    classify_exception,
    format_exception_detail,
)

SORT_CATEGORIES = (
    "frame",
    "range",
    "acc_fail",
    "acc_warning",
    "timestamp",
    "center",
    "reference",
    "frame_warning",
    "accuracy",
    "agc",
    "ipd",
    "total_fail",
    "normal",
)

_ISSUE_CATEGORY_MAP = {
    "frame_fail": "frame",
    "range_fail": "range",
    "acc_fail": "acc_fail",
    "timestamp_fail": "timestamp",
    "frame_warning": "frame_warning",
    "reference_fail": "reference",
    "acc_warning": "acc_warning",
    "center_fail": "center",
}
_TRAILING_CATEGORY_ORDER = ("agc", "ipd", "total_fail", "normal")


def issue_category_order(
    issue_priority: Optional[Sequence[str]] = None, accuracy_marks: Sequence[Any] = ()
) -> Tuple[str, ...]:
    """返回检查结果汇总/分拣使用的类别顺序。

    基础类别跟随规则中的 ``issue_priority``；``accuracy`` 项展开为准确度
    marks 的声明顺序。AGC、Ipd 及兜底类别始终追加在末尾。
    """
    categories: List[str] = []
    for issue_id in normalize_check_issue_priority(issue_priority):
        if issue_id == "accuracy":
            for mark in accuracy_marks:
                category = str(getattr(mark, "category", "") or "").strip()
                if category and category not in categories:
                    categories.append(category)
            continue
        mapped = _ISSUE_CATEGORY_MAP.get(issue_id)
        if mapped and mapped not in categories:
            categories.append(mapped)
    for category in _TRAILING_CATEGORY_ORDER:
        if category not in categories:
            categories.append(category)
    return tuple(categories)


_MAX_FILE_WORKERS = 32

_FULL_REPORT_HEADER = {
    "文件名",
    "芯片",
    "总异常(结果)",
    "场景分类",
    "主要异常项",
    "文件相对路径",
}
_COMPACT_REPORT_HEADER = {
    "文件名",
    "场景分类",
    "文件相对路径",
    "芯片",
    "检查项",
    "状态",
    "通道",
}


def _is_check_report_csv(path: Path) -> bool:
    """按表头识别 check 完整报告和 compact 报告。"""
    try:
        with path.open("r", newline="", encoding="utf-8-sig") as handle:
            header = {column.strip() for column in next(csv.reader(handle))}
    except (OSError, UnicodeError, csv.Error, StopIteration):
        return False
    return _FULL_REPORT_HEADER.issubset(header) or _COMPACT_REPORT_HEADER.issubset(header)


def _discover_check_inputs(target: Path) -> List[Path]:
    """发现待检查 CSV；报告识别延后到文件读取失败时执行。"""
    if target.is_file():
        return [target]
    return sorted(target.rglob("*.csv"))


def _is_failed_check_report(item: ItemResult, path: Path) -> bool:
    """仅对失败/跳过文件识别 check 完整报告和 compact 报告。"""
    if item.status not in {ItemStatus.SKIP, ItemStatus.FAIL}:
        return False
    return _is_check_report_csv(path)


def _compact_report_path(report_path: Path) -> Path:
    """根据完整报告路径生成对应的精简报告路径。"""
    return report_path.with_name(f"{report_path.stem}_compact{report_path.suffix}")


def _is_xlsx_report(path: Path) -> bool:
    """按后缀判断报告输出是否为 XLSX 格式。"""
    return path.suffix.lower() == ".xlsx"


TRAILING_CHECK_CATEGORIES = {
    "AGC调光": "agc",
    "AGC变化": "agc",
    "Ipd转换": "ipd",
}


# 主要异常与分拣共用的稳定 ID 映射；优先级顺序由规则中的 issue_priority 决定。
PRIMARY_RULES = {
    "frame_fail": (("帧完整性(结果)",), "FAIL", "frame", "帧不完整"),
    "range_fail": (("数据范围(结果)",), "FAIL", "range", "数据范围异常"),
    "acc_fail": (("ACC异常(结果)",), "FAIL", "acc_fail", "ACC异常"),
    "timestamp_fail": (("时间戳间隔(结果)",), "FAIL", "timestamp", "时间戳异常"),
    "frame_warning": (("帧完整性(结果)",), "WARNING", "frame_warning", "首帧非0"),
    "reference_fail": (("心率金标(结果)", "血氧金标(结果)"), "FAIL", "reference", "金标异常"),
    "acc_warning": (("ACC异常(结果)",), "WARNING", "acc_warning", "ACC警告"),
    "center_fail": (("数据居中(结果)",), "FAIL", "center", "数据未居中"),
    "accuracy": (("准确度标定分类",), "__PRESENT__", "__accuracy__", ""),
}
_TRAILING_PRIMARY_RULES = (
    (("AGC变化(结果)",), "FAIL", "agc", "AGC异常"),
    (("AGC调光(结果)",), "FAIL", "agc", "AGC异常"),
    (("Ipd转换(结果)",), "FAIL", "ipd", "Ipd转换异常"),
)


def _primary_match(
    row: Dict[str, str], issue_priority: Optional[Sequence[str]] = None
) -> Tuple[str, str]:
    """返回报告行的统一优先级匹配结果（目录分类、中文摘要）。"""

    def match_rule(
        rule: Optional[Tuple[Tuple[str, ...], str, str, str]]
    ) -> Optional[Tuple[str, str]]:
        if rule is None:
            return None
        columns, expected, category, label = rule
        if expected == "__PRESENT__":
            value = row.get(columns[0], "").strip()
            if value:
                return _safe_category_name(value), row.get("准确度标定说明", "").strip() or value
            return None
        if any(row.get(column, "").strip().upper() == expected for column in columns):
            return category, label
        return None

    for rule_id in normalize_check_issue_priority(issue_priority):
        matched = match_rule(PRIMARY_RULES.get(rule_id))
        if matched:
            return matched
    for rule in _TRAILING_PRIMARY_RULES:
        matched = match_rule(rule)
        if matched:
            return matched
    return "", ""


def primary_issue(row: Dict[str, str], issue_priority: Optional[Sequence[str]] = None) -> str:
    """按统一优先级返回报告行的主要异常中文摘要。"""
    _, label = _primary_match(row, issue_priority)
    if label:
        return label
    failed = sorted(
        column[: -len("(结果)")]
        for column, value in row.items()
        if column.endswith("(结果)")
        and column != "总异常(结果)"
        and (value or "").strip().upper() == "FAIL"
        and column[: -len("(结果)")] not in TRAILING_CHECK_CATEGORIES
    )
    if failed:
        return failed[0]
    if row.get("总异常(结果)", "").strip().upper() == "FAIL":
        return "未分类异常"
    return "正常"


def _safe_category_name(check_name: str) -> str:
    """将扩展检查项名称转换为单个安全目录名。"""
    name = check_name.replace("\\", "/").split("/")[-1]
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "total_fail"


def _fallback_check_category(row: Dict[str, str]) -> str:
    """识别低优先级检查项，未知项保留检查名称作为独立目录。"""
    failed = {
        column[: -len("(结果)")]
        for column, value in row.items()
        if column.endswith("(结果)")
        and column != "总异常(结果)"
        and (value or "").strip().upper() == "FAIL"
    }
    for check_name in ("AGC调光", "AGC变化", "Ipd转换"):
        if check_name in failed:
            return TRAILING_CHECK_CATEGORIES[check_name]
    unknown = sorted(failed - set(TRAILING_CHECK_CATEGORIES))
    return _safe_category_name(unknown[0]) if unknown else ""
    return ""


def _sort_category(row: Dict[str, str], issue_priority: Optional[Sequence[str]] = None) -> str:
    """按异常优先级为单个报告行选择唯一分拣目录。"""
    status = row.get("总异常(结果)", "").strip().upper()
    if row.get("execution_status", "completed") != "completed" or status not in (
        "PASS",
        "FAIL",
        "WARNING",
    ):
        return "unknown"
    if row.get("review_status") == "pending" and status != "FAIL":
        return "pending"
    category, _ = _primary_match(row, issue_priority)
    if category:
        return category
    if status == "FAIL":
        return _fallback_check_category(row) or "total_fail"
    return "normal"


def _detect_chip(csv_file: Path) -> Optional[str]:
    try:
        first_line = csv_file.open("r", encoding="utf-8", errors="ignore").readline().lower()
    except Exception:
        return None
    for chip in ("gh3036", "gh3220", "gh3300"):
        if chip in first_line:
            return chip
    return None


@dataclass
class _FileCheckContext:
    """单个文件检查的共享输入。

    列解析结果在文件生命周期内固定；数值列按需转换并缓存，避免不同检查项
    为同一列重复执行 ``to_numeric``。这些字段只供 check operation 内部使用。
    """

    path: Path
    chip: str
    chip_rule: Any
    frame: pd.DataFrame
    checker: Any
    data_columns: List[str]
    frame_column: str
    acc_columns: List[str]
    ipd_columns: List[str]
    agc_columns: List[str]
    excluded_zero_data_columns: List[str] = field(default_factory=list)
    excluded_zero_ipd_columns: List[str] = field(default_factory=list)
    _numeric_columns: Dict[Tuple[str, ...], pd.DataFrame] = field(default_factory=dict)
    _timestamp_analysis: Dict[str, Tuple[Optional[pd.Series], str]] = field(default_factory=dict)
    _sample_positions: Dict[Tuple[float, str], np.ndarray] = field(default_factory=dict)
    _sample_frames: Dict[
        Tuple[str, str, str, Optional[str], float, Tuple[int, ...]], pd.DataFrame
    ] = field(default_factory=dict)

    @classmethod
    def create(cls, path: Path, chip: str, chip_rule: Any, frame: pd.DataFrame, checker: Any):
        def resolve(method_name: str, default, *, needs_frame: bool = False):
            method = getattr(checker, method_name, None)
            if method is None:
                return default
            return method(frame) if needs_frame else method()

        data_columns = [
            column for column in resolve("_get_data_columns", []) if column in frame.columns
        ]
        frame_column = resolve("_resolve_frame_column", "", needs_frame=True)
        acc_columns = resolve("_resolve_acc_columns", [], needs_frame=True)
        ipd_columns = [
            column for column in resolve("_get_ipd_columns", []) if column in frame.columns
        ]
        agc_columns = [
            column for column in resolve("_get_agc_columns", []) if column in frame.columns
        ]
        context = cls(
            path=path,
            chip=chip,
            chip_rule=chip_rule,
            frame=frame,
            checker=checker,
            data_columns=data_columns,
            frame_column=frame_column,
            acc_columns=acc_columns,
            ipd_columns=ipd_columns,
            agc_columns=agc_columns,
        )
        # DataChecker's existing resolution methods remain source-compatible while
        # using this file-scoped result for every subsequent check.
        checker._check_context = context
        return context

    def numeric(self, columns: Tuple[str, ...]) -> pd.DataFrame:
        """Return a lazily converted numeric view for the requested columns."""
        key = tuple(columns)
        cached = self._numeric_columns.get(key)
        if cached is None:
            cached = self.frame.loc[:, list(key)].apply(pd.to_numeric, errors="coerce")
            self._numeric_columns[key] = cached
        return cached

    def timestamp_analysis(self, column: str) -> Tuple[Optional[pd.Series], str]:
        """解析并缓存时间戳间隔，供检查和采样率预测共同使用。"""
        cached = self._timestamp_analysis.get(column)
        if cached is None:
            parser = getattr(self.checker, "_parse_timestamp_intervals_ms", None)
            if parser is None:
                # Test doubles and compatible checker implementations may not
                # expose the private parser; defer parsing to their public check.
                cached = (None, "")
                self._timestamp_analysis[column] = cached
                return cached
            cached = parser(self.frame[column])
            self._timestamp_analysis[column] = cached
        return cached

    def sample_positions(self, *, sample_rate: float, online_column: str) -> np.ndarray:
        key = (float(sample_rate), online_column)
        cached = self._sample_positions.get(key)
        if cached is None:
            from health_tools.core.check_sampling import build_sample_positions

            cached = build_sample_positions(
                self.frame, sample_rate=sample_rate, online_column=online_column
            )
            self._sample_positions[key] = cached
        return cached

    def sample_frame(
        self,
        *,
        positions: np.ndarray,
        sample_rate: float,
        timestamp_column: str,
        ref_column: str,
        online_column: str,
        comp_column: Optional[str],
    ) -> pd.DataFrame:
        key = (
            timestamp_column,
            ref_column,
            online_column,
            comp_column,
            float(sample_rate),
            tuple(int(value) for value in np.asarray(positions, dtype=np.int64)),
        )
        cached = self._sample_frames.get(key)
        if cached is None:
            from health_tools.core.check_sampling import sample_check_seconds

            cached = sample_check_seconds(
                self.frame,
                positions=positions,
                timestamp_column=timestamp_column,
                ref_column=ref_column,
                online_column=online_column,
                comp_column=comp_column,
            )
            self._sample_frames[key] = cached
        return cached


def _rule_mismatch(
    checker,
    frame,
    checks,
    timestamp_column,
    chip,
    require_acc,
    ref_hr_column=None,
    ref_spo2_column=None,
) -> str:
    missing = []
    cached = getattr(checker, "_check_context", None)
    data_columns = (
        cached.data_columns
        if cached is not None and cached.frame is frame
        else [column for column in checker._get_data_columns() if column in frame.columns]
    )
    frame_column = (
        cached.frame_column
        if cached is not None and cached.frame is frame
        else checker._resolve_frame_column(frame)
    )
    has_data_columns = bool(data_columns) or bool(getattr(cached, "excluded_zero_data_columns", ()))
    if ({"range", "center"} & checks) and not has_data_columns:
        missing.append("数据列")
    if "frame" in checks and not frame_column:
        missing.append("帧号列")
    if "ipd" in checks and chip.startswith("gh3036"):
        ipd_columns = (
            cached.ipd_columns
            if cached is not None and cached.frame is frame
            else [column for column in checker._get_ipd_columns() if column in frame.columns]
        )
        has_ipd_columns = bool(ipd_columns) or bool(
            getattr(cached, "excluded_zero_ipd_columns", ())
        )
        if not has_ipd_columns or not has_data_columns:
            missing.append("Ipd/Rawdata列")
    acc_columns = (
        cached.acc_columns
        if cached is not None and cached.frame is frame
        else checker._resolve_acc_columns(frame)
    )
    if require_acc and not acc_columns:
        missing.append("ACC列")
    if timestamp_column and timestamp_column not in frame.columns:
        missing.append(f"时间戳列 {timestamp_column}")
    if "ref" in checks:
        if ref_hr_column and ref_hr_column not in frame.columns:
            missing.append(f"心率金标列 {ref_hr_column}")
        if ref_spo2_column and ref_spo2_column not in frame.columns:
            missing.append(f"血氧金标列 {ref_spo2_column}")
    return f"列结构不符合规则，缺少 {'、'.join(dict.fromkeys(missing))}" if missing else ""


def _relative_path(path: Path, base: Optional[Path]) -> str:
    if base is None:
        return path.name
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.name


def _item_issue(item: ItemResult) -> str:
    """合并分类原因和底层异常详情，避免报告只显示笼统原因。"""
    reason = (item.reason or "未知原因").strip()
    detail = (item.detail or "").strip()
    if not detail or detail == reason or detail in reason:
        return reason
    return f"{reason}：{detail}"


def _compile_scene_regex(pattern: Optional[str]):
    if not pattern:
        return None
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        raise RequestValidationError(f"scene-regex 正则无效: {exc}") from exc
    if "scene" not in compiled.groupindex:
        raise RequestValidationError("scene-regex 必须包含命名捕获组 (?P<scene>...)")
    return compiled


def _scene_for_path(compiled, relative_path: str) -> Tuple[str, str, str]:
    if compiled is None:
        return "default", "default", "default"
    match = compiled.search(relative_path)
    if not match:
        return "default", "default", "default"
    groups = match.groupdict()
    return (
        groups.get("scene") or "default",
        groups.get("name") or "default",
        groups.get("hand") or "default",
    )


def _anomaly_fields(anomaly) -> List[object]:
    if anomaly.count <= 0:
        return [0, "-", "-"]
    return [
        anomaly.count,
        anomaly.max_duration,
        "'" + ",".join(str(value) for value in anomaly.frames[:10]),
    ]


_DEFAULT_ACCURACY_METHODS = (
    "mae",
    "within_5",
    "within_10",
    "within_15",
    "rmse",
    "correlation",
)


def _resolve_accuracy_methods(request: CheckRequest) -> List[str]:
    """按请求阈值覆盖规则中的 within_N 方法。"""
    return resolve_accuracy_methods(request.accuracy_methods, request.accuracy_thresholds)


def _accuracy_methods(reports) -> List[str]:
    configured = next(
        (
            tuple(getattr(report, "accuracy_methods", ()))
            for report in reports
            if getattr(report, "accuracy_methods", ())
        ),
        (),
    )
    if not any(getattr(r, "accuracy_result", None) is not None for r in reports):
        return []
    methods = list(configured or _DEFAULT_ACCURACY_METHODS)
    for report in reports:
        result = getattr(report, "accuracy_result", None)
        for values in (getattr(result, "online", None), getattr(result, "comp", None)):
            if values:
                for method in values:
                    if method != "samples" and method not in methods:
                        methods.append(method)
    return methods


def _accuracy_header(prefix, methods, report):
    if not methods:
        return []
    labels = [f"{prefix}准确度样本数"]
    for method in methods:
        hit = method.startswith("within_") or any(
            t.get("name") == method for t in report.thresholds
        )
        label = "相关系数" if method == "correlation" else " " + metric_label(report, method)
        labels.append(prefix + label + ("准确度" if hit else ""))
    return labels


def _accuracy_values(result, methods: List[str], report) -> List[object]:
    if not methods:
        return []
    if result is None:
        return ["-"] * (len(methods) + 1)
    values = result or {}
    row: List[object] = [values.get("samples", "-")]
    for method in methods:
        value = values.get(method)
        if value is None:
            row.append("" if result.get("samples") == 0 else "-")
        elif method.startswith("within_") or any(
            t.get("name") == method for t in report.thresholds
        ):
            row.append(f"{float(value):.2f}%")
        else:
            row.append(f"{float(value):.2f}")
    return row


def _accuracy_mark_values(report) -> Tuple[str, str]:
    result = getattr(report, "accuracy_result", None)
    mark = getattr(result, "matched_mark", None) if result else None
    return (mark.category, mark.label) if mark else ("", "")


def _category_descriptions(
    issue_priority: Optional[Sequence[str]], accuracy_marks: Sequence[Any]
) -> Dict[str, Tuple[str, str]]:
    """把 issue_priority 展开为分类说明表使用的 (判断条件, 说明) 映射。

    键为展开后的分类名（如 "frame" 或准确度标记分类值）：稳定异常组按
    PRIMARY_RULES 的状态列构建判断条件并取规则标签为说明，准确度标记统一
    使用「准确度标定分类非空」作为判断条件、标记标签为说明。
    """
    descriptions: Dict[str, Tuple[str, str]] = {}
    for rule_id in normalize_check_issue_priority(issue_priority):
        if rule_id == "accuracy":
            for mark in accuracy_marks:
                category = str(getattr(mark, "category", "") or "").strip()
                if category:
                    descriptions[category] = ("准确度标定分类非空", mark.label)
            continue
        rule = PRIMARY_RULES.get(rule_id)
        if rule is None:
            continue
        columns, expected, category, label = rule
        if expected == "__PRESENT__":
            continue
        descriptions[category] = (" 或 ".join(f"{column}={expected}" for column in columns), label)
    return descriptions


def _report_columns(reports, acc_reports, include_axis: bool) -> Tuple[List[str], List[str]]:
    """构建完整报告 CSV/XLSX 共用的列（主要异常列提前）。

    返回 ``(header, output_header)``：``header`` 为全部列的原始顺序，``output_header``
    为把主要异常列提前后的输出列顺序；``_save_report`` 与 ``_report_rows_for_xlsx``
    共用同一实现，保证 CSV 与 XLSX 列完全一致。
    """
    check_names: List[str] = []
    for report in reports:
        for result in report.results:
            if result.name not in check_names:
                check_names.append(result.name)
    methods = _accuracy_methods(reports)
    header = ["文件名", "芯片", "总异常(结果)"]
    for name in check_names:
        header.extend([f"{name}(结果)", f"{name}(说明)"])
        if name in {"心率金标", "血氧金标"}:
            header.append(f"{name}(异常时间)")
    if acc_reports:
        header.extend(
            [
                "ACC全零次数",
                "ACC全零最长帧",
                "ACC全零前10帧",
                "ACC静止XYZ次数",
                "ACC静止XYZ最长帧",
                "ACC静止XYZ前10帧",
                "ACC循环XYZ次数",
                "ACC循环XYZ最长帧",
                "ACC循环XYZ前10帧",
            ]
        )
        if include_axis:
            for kind in ("静止", "循环"):
                for axis in "XYZ":
                    header.extend(
                        [f"ACC{kind}{axis}次数", f"ACC{kind}{axis}最长帧", f"ACC{kind}{axis}前10帧"]
                    )
    header.extend(["场景分类", "姓名", "手别", "主要异常项"])
    header.extend(_accuracy_header("Online", methods, reports[0] if reports else None))
    header.extend(_accuracy_header("Comp", methods, reports[0] if reports else None))
    if methods:
        header.extend(["准确度标定分类", "准确度标定说明"])
    header.append("文件相对路径")
    leading_columns = [
        "文件名",
        "芯片",
        "总异常(结果)",
        "场景分类",
        "姓名",
        "手别",
        "主要异常项",
    ]
    output_header = leading_columns + [column for column in header if column not in leading_columns]
    return header, output_header


def _report_output_header(reports, acc_reports, include_axis: bool) -> List[str]:
    """返回完整报告 CSV/XLSX 共用的输出列顺序（主要异常列提前）。"""
    return _report_columns(reports, acc_reports, include_axis)[1]


def _report_rows_for_xlsx(
    reports,
    acc_reports,
    base: Path,
    include_axis: bool,
    items=(),
    issue_priority: Optional[Sequence[str]] = None,
) -> List[Dict[str, object]]:
    """构建完整报告的行字典列表，与 CSV 写出共用同一语义。

    返回的行以 ``_report_output_header`` 的输出列顺序为键，覆盖全部报告行与
    未进入报告的跳过/失败条目行；状态、准确度、主要异常与跳过的取值和格式
    与 CSV 完全一致，供 CSV 与 XLSX 复用。
    """
    header, output_header = _report_columns(reports, acc_reports, include_axis)
    check_names: List[str] = []
    for report in reports:
        for result in report.results:
            if result.name not in check_names:
                check_names.append(result.name)
    methods = _accuracy_methods(reports)
    rows: List[Dict[str, object]] = []
    report_paths = {report.file_path.resolve() for report in reports}
    for report in reports:
        row: List[object] = [report.file_path.name, report.chip, report.total_status]
        result_map = {result.name: result for result in report.results}
        for name in check_names:
            result = result_map.get(name)
            row.extend([result.status, result.summary] if result else ["-", "-"])
            if name in {"心率金标", "血氧金标"}:
                metric: Dict[str, Any] = (
                    next(iter(result.channel_metrics.values()), {}) if result else {}
                )
                row.append(metric.get("abnormal_times", "") if result else "-")
        if acc_reports:
            acc = acc_reports.get(report.file_path)
            if acc:
                row.extend(_anomaly_fields(acc.zero))
                row.extend(_anomaly_fields(acc.static_xyz))
                row.extend(_anomaly_fields(acc.cyclic_xyz))
                if include_axis:
                    for name in (
                        "static_x",
                        "static_y",
                        "static_z",
                        "cyclic_x",
                        "cyclic_y",
                        "cyclic_z",
                    ):
                        row.extend(_anomaly_fields(getattr(acc, name)))
            else:
                row.extend(["-"] * (27 if include_axis else 9))
        accuracy_result = getattr(report, "accuracy_result", None)
        row.extend(
            [
                report.scene,
                report.name,
                report.hand,
                primary_issue(
                    {
                        **{k: str(v) for k, v in zip(header, row)},
                        "准确度标定分类": _accuracy_mark_values(report)[0],
                        "准确度标定说明": _accuracy_mark_values(report)[1],
                    },
                    issue_priority,
                ),
            ]
        )
        row.extend(_accuracy_values(getattr(accuracy_result, "online", None), methods, report))
        row.extend(_accuracy_values(getattr(accuracy_result, "comp", None), methods, report))
        if methods:
            row.extend(_accuracy_mark_values(report))
        row.append(_relative_path(report.file_path, base))
        row_by_name = dict(zip(header, row))
        info = summarize(report)
        row_by_name["总异常(结果)"] = info["quality_status"]
        if info["quality_status"] == "UNKNOWN" or info["review_status"] == "pending":
            if row_by_name["主要异常项"] in {"正常", "金标异常", "金标警告"}:
                row_by_name["主要异常项"] = (
                    "待复审" if info["review_status"] == "pending" else "证据不足"
                )
        rows.append({**{column: row_by_name[column] for column in output_header}, **info})
    for item in items:
        item_path = Path(item.input)
        try:
            resolved_path = item_path.resolve()
        except OSError:
            resolved_path = item_path
        if resolved_path in report_paths:
            continue
        reason = _item_issue(item)
        status = getattr(item.status, "value", str(item.status))
        rows.append(
            {
                "文件名": item_path.name,
                "芯片": "",
                "总异常(结果)": "UNKNOWN",
                "quality_status": "UNKNOWN",
                "review_status": "not_applicable",
                "execution_status": (
                    "error"
                    if status == "FAIL"
                    else "partial" if item.category == "MISSING_COLUMN" else "skipped"
                ),
                "reason_code": "READ_ERROR" if status == "FAIL" else item.category or "SKIPPED",
                "reason": reason,
                "主要异常项": f"{'跳过' if status == 'SKIP' else '失败'}：{reason}",
                "文件相对路径": _relative_path(item_path, base),
            }
        )
    return rows


def _save_report(
    reports,
    acc_reports,
    output: Path,
    base: Path,
    include_axis: bool,
    items=(),
    issue_priority: Optional[Sequence[str]] = None,
) -> None:
    rows = _report_rows_for_xlsx(reports, acc_reports, base, include_axis, items, issue_priority)
    output_header = list(
        dict.fromkeys(key for row in rows for key in row)
    ) or _report_output_header(reports, acc_reports, include_axis)
    output_header.remove("文件相对路径")
    output_header.append("文件相对路径")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(output_header)
        for row in rows:
            writer.writerow([row.get(column, "") for column in output_header])


COMPACT_HEADER = [
    "文件名",
    "场景分类",
    "姓名",
    "手别",
    "文件相对路径",
    "芯片",
    "检查项",
    "状态",
    "通道",
    "异常数",
    "总数",
    "异常占比",
    "偏低占比",
    "偏高占比",
    "近0占比",
    "近满量程占比",
    "AGC变化次数",
    "AGC有效对数",
    "AGC变化占比",
    "金标范围异常数",
    "金标非零占比",
    "金标阶跃次数",
    "金标阶跃阈值",
    "金标最大阶跃变化",
    "金标最大阶跃时间",
    "金标最长静止帧",
    "金标静止帧阈值",
    "金标异常时间",
    "说明",
    "比较对象",
    "准确度指标",
    "准确度阈值",
    "明细编号",
    "metric",
]


def _format_compact_percent(value) -> str:
    """将精简报告中的比例统一格式化为两位小数百分比。"""
    if value is None or value == "":
        return ""
    try:
        return f"{float(value):.2f}%"
    except (TypeError, ValueError):
        return str(value)


def _format_mark_display(values: List[Optional[float]]) -> Union[str, float]:
    """把条件数值列表格式化为展示串；无法计算的跳过，全空返回空串。

    仅一个可计算条件时返回原始浮点，XLSX 写出为数值单元格（避免"数字以文本
    形式存储"警告），CSV 经 str(float) 写出保持一致；多个条件时各值四舍五入
    到两位小数后用逗号连接（组合展示保持文本串）。
    """
    computable = [value for value in values if value is not None]
    if not computable:
        return ""
    if len(computable) == 1:
        return computable[0]
    return ", ".join(f"{round(value, 2)}" for value in computable)


def _compact_rows_for_xlsx(reports, base: Path) -> List[Dict[str, object]]:
    """构建精简报告的行字典列表，与 CSV 写出共用同一语义（键为 COMPACT_HEADER）。

    仅包含 WARNING/FAIL 检查项的通道长表，并追加准确度标定命中行；值格式
    （如 ``_format_compact_percent``）与 CSV 完全一致。
    """
    rows: List[Dict[str, object]] = []
    for report in reports:
        agc_metrics = {}
        for result in report.results:
            if result.name == "AGC调光":
                agc_metrics = result.channel_metrics
                break
        for result in report.results:
            if result.status not in {"WARNING", "FAIL", "MISSING", "ERROR"}:
                continue
            metrics = result.channel_metrics or {"-": {}}
            for channel, metric in metrics.items():
                agc_count = metric.get("change_count", "")
                agc_total = metric.get("total_count", "")
                agc_ratio = metric.get("change_ratio", "")
                if not agc_count and channel != "-":
                    suffix = channel.lower().replace("rawdata", "").replace("ch", "")
                    for agc_name, agc_metric in agc_metrics.items():
                        agc_suffix = agc_name.lower().replace("agc_info_", "").replace("ch", "")
                        if agc_suffix == suffix:
                            agc_count = agc_metric.get("change_count", "")
                            agc_total = agc_metric.get("total_count", "")
                            agc_ratio = agc_metric.get("change_ratio", "")
                            break
                rows.append(
                    {
                        "文件名": report.file_path.name,
                        "场景分类": report.scene,
                        "姓名": report.name,
                        "手别": report.hand,
                        "文件相对路径": _relative_path(report.file_path, base),
                        "芯片": report.chip,
                        "检查项": result.name,
                        "状态": result.status,
                        "通道": channel,
                        "异常数": metric.get("abnormal_count", ""),
                        "总数": metric.get("total_count", ""),
                        "异常占比": _format_compact_percent(
                            metric.get("abnormal_ratio", result.abnormal_ratio)
                            if metric.get("total_count") and "abnormal_count" in metric
                            else ""
                        ),
                        "偏低占比": _format_compact_percent(metric.get("low_ratio", "")),
                        "偏高占比": _format_compact_percent(metric.get("high_ratio", "")),
                        "近0占比": _format_compact_percent(metric.get("near_zero_ratio", "")),
                        "近满量程占比": _format_compact_percent(metric.get("near_full_ratio", "")),
                        "AGC变化次数": agc_count,
                        "AGC有效对数": agc_total,
                        "AGC变化占比": _format_compact_percent(agc_ratio),
                        "金标范围异常数": metric.get("range_abnormal_count", ""),
                        "金标非零占比": _format_compact_percent(metric.get("nonzero_ratio", "")),
                        "金标阶跃次数": metric.get("step_count", ""),
                        "金标阶跃阈值": metric.get("step_threshold", ""),
                        "金标最大阶跃变化": metric.get("max_step_change", ""),
                        "金标最大阶跃时间": metric.get("max_step_time", ""),
                        "金标最长静止帧": metric.get("longest_static_frames", ""),
                        "金标静止帧阈值": metric.get("static_frame_threshold", ""),
                        "金标异常时间": metric.get("abnormal_times", ""),
                        "说明": result.summary,
                        "比较对象": "",
                        "准确度指标": "",
                        "准确度阈值": "",
                    }
                )
        accuracy = getattr(report, "accuracy_result", None)
        mark = getattr(accuracy, "matched_mark", None) if accuracy else None
        if mark:
            from health_tools.core.check_accuracy import accuracy_mark_values

            accuracy_result = cast(CheckAccuracyResult, accuracy)
            first = mark.conditions[0]
            source, metric = first.left.split(".", 1)
            values = getattr(accuracy_result, source, None) or {}
            metric_values = accuracy_mark_values(accuracy_result, mark)
            metric_value = _format_mark_display(metric_values)
            has_right = any(condition.right for condition in mark.conditions)
            row: Dict[str, object] = {key: "" for key in COMPACT_HEADER}
            row.update(
                {
                    "文件名": report.file_path.name,
                    "场景分类": report.scene,
                    "姓名": report.name,
                    "手别": report.hand,
                    "文件相对路径": _relative_path(report.file_path, base),
                    "芯片": report.chip,
                    "检查项": "准确度标定",
                    "状态": "WARNING",
                    "通道": source,
                    "异常数": metric_value,
                    "总数": (values.get("samples", "") if values else ""),
                    "异常占比": _format_compact_percent(metric_value),
                    "说明": mark.label,
                    "比较对象": ("Online vs Comp" if has_right else "Ref"),
                    "准确度指标": metric_label(report, metric),
                    "准确度阈值": first.threshold,
                }
            )
            rows.append(row)
    return rows


def _save_compact_report(reports, output: Path, base: Path) -> None:
    """保存仅包含 WARNING/FAIL 检查项的通道长表。"""
    rows = _compact_rows_for_xlsx(reports, base)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=COMPACT_HEADER)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _write_sort_list(path: Path, rows: List[List[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["文件名", "文件相对路径", "目标路径", "状态", "原因", "分类", "场景分类"])
        writer.writerows(rows)


def _xlsx_cell_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _is_sort_path_within_base(path: Path, base: Path) -> bool:
    try:
        resolved_base = base.resolve()
        resolved_path = path.resolve()
    except (OSError, RuntimeError):
        return False
    return resolved_path.is_relative_to(resolved_base)


def read_check_report(report: Path | CheckResult, metric=None, *, request=None, rule_file=None):
    """读取指定总表，优先从配套摘要获取明细，保持旧版表格可读。"""
    import json

    if isinstance(report, CheckResult):
        rows = [{k: "" if v is None else str(v) for k, v in row.items()} for row in report.rows]
        for row in rows:
            row["_events"] = report.events.get(row["文件相对路径"], "[]")
        return list(dict.fromkeys(k for row in rows for k in row)), rows, list(report.details)
    summary = (
        report
        if report.suffix.lower() == ".json"
        else report.with_name(report.stem + "_summary.json")
    )
    details = []
    if summary.is_file():
        try:
            data = json.loads(summary.read_text(encoding="utf-8-sig"))
            if data["schema_version"] != 1 or not isinstance(data["files"], list):
                raise ValueError("不支持的 schema_version 或 files")
            if metric and data.get("metric") and metric != data["metric"]:
                raise ValueError(f"指标不一致: {metric} / {data['metric']}")
            if rule_file:
                from health_tools.api.check_evidence import rule_digest

                if data.get("rule_file_sha256") != rule_digest(rule_file):
                    raise ValueError("检查规则文件已变化或缺少规则摘要")
            if request is not None:
                mapping = data.get("column_mapping", {})
                for name, expected in (
                    ("reference", request.ref_column),
                    ("prediction", request.pred_column),
                    ("timestamp", request.timestamp_column),
                ):
                    if expected and mapping.get(name) and expected != mapping[name]:
                        raise ValueError(f"{name} 列变化: {mapping[name]} / {expected}")
                if request.sample_rate and any(
                    row.get("detected_hz") and float(row["detected_hz"]) != request.sample_rate
                    for row in data["files"]
                ):
                    raise ValueError(f"指定采样率 {request.sample_rate} Hz 与检测值不一致")
            if report != summary and (
                data["outputs"][0] != report.name or data["report_sha256"] != digest(report)
            ):
                raise ValueError("总表文件名或 SHA-256 不匹配")
            rows = [
                {
                    k: "" if v is None else str(v)
                    for k, v in row.items()
                    if k not in {"items", "accuracy", "events", "reviewed_accuracy"}
                }
                for row in data["files"]
            ]
            for row, source in zip(rows, data["files"]):
                row["_events"] = json.dumps(source.get("events", []), ensure_ascii=False)
            header = list(dict.fromkeys(k for row in rows for k in row))
            details = data["details"]
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            raise RequestValidationError(f"检查报告过期或摘要无效 {summary}: {exc}") from exc
    else:
        header, rows = _read_sort_report(report)
        if "检查项" in header and "总异常(结果)" not in header:
            return header, [], rows
        if report.suffix.lower() == ".csv" and _compact_report_path(report).is_file():
            _, details = _read_sort_report(_compact_report_path(report))
        if report.suffix.lower() == ".xlsx":
            book = load_workbook(report, read_only=True, data_only=True)
            try:
                if "精简总表" in book.sheetnames:
                    values = book["精简总表"].iter_rows(values_only=True)
                    keys = next(values, ())
                    details = [dict(zip(keys, line)) for line in values]
            finally:
                book.close()
    seen = set()
    for row in rows:
        key = (row.get("文件相对路径") or row.get("文件名") or "").replace(chr(92), "/").casefold()
        if key and key in seen:
            raise RequestValidationError(f"检查报告路径重复，无法唯一匹配: {key}")
        seen.add(key)
        if metric and row.get("metric") and row["metric"] != metric:
            raise RequestValidationError("检查报告指标不一致")
        if (
            row.get("test_id")
            and not row.get("preflight_state")
            and row.get("test_id") != row.get("文件相对路径")
        ):
            raise RequestValidationError(f"检查报告测试 ID 与路径不一致: {key}")
        if row.get("quality_status"):
            if row["quality_status"] != row.get("总异常(结果)"):
                raise RequestValidationError(f"检查报告状态不一致: {key}")
            continue
        status = row.get("总异常(结果)", "")
        if row.get("心率金标(结果)") in ("FAIL", "WARNING") and metric != "spo2":
            row["review_status"] = "pending"
        if any(row.get(k + "(结果)") in ("FAIL", "WARNING") for k in ("心率金标", "血氧金标")):
            row["历史主要异常项"] = row.get("主要异常项", "")
            for key in ("心率金标", "血氧金标"):
                if key + "(结果)" in row:
                    row["历史" + key] = row[key + "(结果)"]
                    row[key + "(结果)"] = "NOT_APPLICABLE"
            statuses = {v for k, v in row.items() if k.endswith("(结果)") and k != "总异常(结果)"}
            status = next((k for k in ("FAIL", "WARNING", "PASS") if k in statuses), "UNKNOWN")
            row["主要异常项"] = ""
        if status not in ("PASS", "FAIL", "WARNING"):
            status = "UNKNOWN"
            row["reason"] = "历史报告缺证据"
        row["总异常(结果)"] = status
    return header, rows, details


def _read_sort_report(report: Path) -> Tuple[List[str], List[Dict[str, str]]]:
    suffix = report.suffix.lower()
    if suffix == ".csv":
        with report.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            rows = cast(List[Dict[str, str]], list(reader))
            return cast(List[str], reader.fieldnames or []), rows
    if suffix != ".xlsx":
        displayed_suffix = report.suffix or "（无后缀）"
        raise RequestValidationError(
            f"不支持的检查报告格式 {displayed_suffix}: {report}；分拣仅支持 .csv 和 .xlsx"
        )

    workbook = None
    try:
        workbook = load_workbook(report, read_only=True, data_only=True)
        if "总表" not in workbook.sheetnames:
            raise RequestValidationError(
                f"XLSX 检查报告缺少“总表”工作表: {report}；请使用 check 生成的报告"
            )
        value_rows = workbook["总表"].iter_rows(values_only=True)
        header_values = next(value_rows, None)
        if header_values is None:
            return [], []
        header = [_xlsx_cell_text(value) for value in header_values]
        seen_headers = set()
        duplicate_headers = set()
        for column in header:
            if column and column in seen_headers:
                duplicate_headers.add(column)
            seen_headers.add(column)
        if duplicate_headers:
            raise RequestValidationError(
                "XLSX 检查报告表头包含重复列: "
                f"{', '.join(sorted(duplicate_headers))}；请确保“总表”第 1 行的非空列名唯一"
            )
        rows = []
        for values in value_rows:
            cells = [_xlsx_cell_text(value) for value in values]
            if not any(cells):
                continue
            rows.append(dict(zip(header, cells)))
        return header, rows
    except RequestValidationError:
        raise
    except Exception as exc:
        raise RequestValidationError(
            f"XLSX 检查报告损坏或无法读取: {report}；请确认文件完整且未被占用（{exc}）"
        ) from exc
    finally:
        if workbook is not None:
            workbook.close()


def _sort_report(
    report: Path,
    output: Path,
    issue_priority: Optional[Sequence[str]] = None,
    *,
    source_root: Optional[Path] = None,
    metric: Optional[str] = None,
    rule_file: Optional[str] = None,
) -> Dict[str, int]:
    header, rows, _ = read_check_report(report, metric, rule_file=rule_file)
    if not header or not any(column.strip() for column in header):
        raise RequestValidationError(
            f"检查报告为空或缺少表头: {report}；请确认第 1 行是中文报告列名"
        )
    required = {"文件名", "总异常(结果)", "文件相对路径"}
    missing = required - set(header)
    if missing:
        raise RequestValidationError(f"检查报告缺少必要列: {', '.join(sorted(missing))}")
    if not rows:
        raise RequestValidationError(f"检查报告没有数据行: {report}；请确认报告包含待分拣记录")
    records: Dict[str, List[List[str]]] = {"normal": [], "abnormal": []}
    stats: Dict[str, int] = {"skipped": 0}
    source_base = source_root if source_root is not None else report.parent
    for row in rows:
        relative_text = row.get("文件相对路径", "").strip()
        file_name = row.get("文件名", "").strip()
        scene = row.get("场景分类", "default") or "default"
        category = _sort_category(row, issue_priority)
        bucket = "normal" if category == "normal" else "abnormal"
        if category in {"unknown", "pending"}:
            records[bucket].append(
                [
                    file_name,
                    relative_text,
                    "",
                    "跳过",
                    row.get("reason") or category,
                    category,
                    scene,
                ]
            )
            stats["skipped"] += 1
            continue
        if not relative_text:
            records[bucket].append([file_name, "", "", "跳过", "文件相对路径为空", category, scene])
            stats["skipped"] += 1
            continue
        relative = Path(relative_text)
        destination_root = (
            output / "normal" if category == "normal" else output / "abnormal" / category
        )
        destination = destination_root / relative
        invalid_relative = (
            relative.is_absolute()
            or relative.anchor
            or relative.drive
            or relative.root
            or ".." in relative.parts
        )
        source = source_base / relative
        paths_within_bases = (
            not invalid_relative
            and _is_sort_path_within_base(source, source_base)
            and _is_sort_path_within_base(destination, output)
        )
        if not paths_within_bases:
            records[bucket].append(
                [
                    file_name,
                    relative_text,
                    "",
                    "跳过",
                    "文件相对路径非法",
                    category,
                    scene,
                ]
            )
            stats["skipped"] += 1
            continue
        if not source.exists() or destination.exists() or destination.is_symlink():
            reason = "源文件不存在" if not source.exists() else "目标文件已存在"
            records[bucket].append(
                [
                    file_name,
                    relative_text,
                    str(destination),
                    "跳过",
                    reason,
                    category,
                    scene,
                ]
            )
            stats["skipped"] += 1
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        if row.get("sha256") and row["sha256"] != digest(source):
            raise RequestValidationError(f"检查报告过期，输入 SHA-256 不匹配: {relative_text}")
        shutil.copy2(source, destination)
        records[bucket].append(
            [
                file_name,
                relative_text,
                str(destination),
                "已复制",
                "",
                category,
                scene,
            ]
        )
        stats[category] = stats.get(category, 0) + 1
    _write_sort_list(output / "normal_files.csv", records["normal"])
    _write_sort_list(output / "abnormal_files.csv", records["abnormal"])
    return stats


def run_check(request: CheckRequest, *, context: Optional[ExecutionContext] = None) -> CheckResult:
    """检查 CSV 数据质量，或按既有报告分拣文件。"""
    from dataclasses import replace

    from health_tools.core.checker import CheckResult as Finding
    from health_tools.core.checker import DataChecker, FileCheckReport
    from health_tools.rules.loader import RuleLoader
    from health_tools.utils.csv_handler import CSVHandler

    if request.metric not in (None, "hr", "spo2"):
        raise RequestValidationError(f"不支持的 metric: {request.metric}")
    if request.ref_spo2_column and not request.metric and not request.ref_hr_column:
        request = replace(request, metric="spo2")
    if request.metric == "hr" and request.ref_spo2_column:
        raise RequestValidationError("metric=hr 与血氧金标列冲突")
    if request.metric == "spo2" and request.ref_hr_column:
        raise RequestValidationError("metric=spo2 与心率金标列冲突")
    if request.metric == "hr" and request.accuracy_enabled:
        request = replace(
            request,
            accuracy_ref_column=request.accuracy_ref_column
            or request.ref_hr_column
            or "REF_RESULT0",
            accuracy_online_column=request.accuracy_online_column or "ALGO_RESULT0",
        )
    if request.metric == "spo2":
        request = replace(
            request,
            ref_hr_column=None,
            accuracy_ref_column=request.accuracy_ref_column
            or request.ref_spo2_column
            or "REF_RESULT5",
            accuracy_online_column=request.accuracy_online_column or "ALGO_RESULT5",
        )
    from health_tools.api.check_evidence import apply_reviews, collect_events, read_reviews

    if request.timestamp_column and request.timestamp_base_ms is None:
        request = replace(request, timestamp_base_ms=40.0)
    reviews = read_reviews(request.review_path)
    if request.review_path and (request.metric != "hr" or request.sort_report):
        raise RequestValidationError("复审仅适用于 --metric hr 普通检查")
    ctx = _context(context)
    if request.sort_report:
        if request.sort_output is None:
            raise RequestValidationError("分拣模式需要 sort_output")
        sort_report_path = request.report_path or Path.cwd() / "check_report.csv"
        source_root = sort_report_path.parent
        if request.input_path is not None:
            source_root = _require_path(request.input_path)
            if not source_root.is_dir():
                raise RequestValidationError(f"分拣输入必须是目录: {source_root}")
        _require_path(sort_report_path, "检查报告")
        ctx.check_cancelled("sort")
        ctx.emit(ProgressEvent("check", "sort", 0, 1, "分拣文件", str(sort_report_path)))
        counts = _sort_report(
            sort_report_path,
            request.sort_output,
            request.issue_priority,
            source_root=source_root,
            metric=request.metric,
            rule_file=request.rule_file,
        )
        sort_artifacts = (
            request.sort_output / "normal_files.csv",
            request.sort_output / "abnormal_files.csv",
        )
        result = CheckResult(BatchResult("check", artifacts=sort_artifacts), sort_counts=counts)
        ctx.emit(ProgressEvent("check", "sort", 1, 1, "完成", str(sort_report_path)))
        return result
    if request.input_path is None:
        raise RequestValidationError("普通检查模式需要 input_path")
    target = _require_path(request.input_path)
    scene_pattern = _compile_scene_regex(request.scene_regex)
    base = target.parent if target.is_file() else target
    files = _discover_check_inputs(target)
    if request.review_path:
        files = [path for path in files if path.resolve() != request.review_path.resolve()]
    if request.output_path:
        outputs = {
            request.output_path.resolve(),
            _compact_report_path(request.output_path).resolve(),
        }
        if any(path.resolve() in outputs and not _is_check_report_csv(path) for path in files):
            raise RequestValidationError("检查报告路径与原始 CSV 冲突")
    checks = (
        set(request.checks.split(","))
        if request.checks
        else {
            "range",
            "ipd",
            "frame",
            "center",
            "acc",
            "agc",
        }
    )
    unknown = checks - {"range", "ipd", "frame", "center", "acc", "agc", "ref"}
    if unknown:
        raise RequestValidationError(f"未知检查项: {', '.join(sorted(unknown))}")
    if request.workers < 1:
        raise RequestValidationError("workers 必须大于 0")
    if not math.isfinite(request.ref_sample_rate) or request.ref_sample_rate <= 0:
        raise RequestValidationError("ref_sample_rate 必须大于 0 且为有限数值")
    if not math.isfinite(request.ref_stale_seconds) or request.ref_stale_seconds <= 0:
        raise RequestValidationError("ref_stale_seconds 必须大于 0 且为有限数值")
    if not math.isfinite(request.ref_warning_seconds) or request.ref_warning_seconds <= 0:
        raise RequestValidationError("ref_warning_seconds 必须大于 0 且为有限数值")
    if not math.isfinite(request.ref_step_threshold) or request.ref_step_threshold < 0:
        raise RequestValidationError("ref_step_threshold 必须大于等于 0 且为有限数值")
    items: List[ItemResult] = []
    reports = []
    acc_reports = {}
    ipd_details = {}
    reference_details = {}

    def check_one(
        path: Path,
    ) -> Tuple[ItemResult, Optional[Any], Optional[Any], Optional[Any], Optional[Any]]:
        chip = request.chip_name or _detect_chip(path)
        if not chip:
            return (
                ItemResult(ItemStatus.SKIP, str(path), reason="无法识别芯片"),
                None,
                None,
                None,
                None,
            )
        try:
            chip_rule = _load_rule(RuleLoader.load_chip_rule, chip, "芯片")
            schema_columns = RuleLoader.expand_columns(getattr(chip_rule, "columns", []) or [])
            configured_acc = getattr(chip_rule, "acc_columns", {}) or {}
            protected_columns = [
                getattr(chip_rule, "frame_column", "") or "",
                *[configured_acc.get(axis, "") for axis in ("x", "y", "z")],
                *[
                    column
                    for column in schema_columns
                    if re.match(r"(?i)^(?:frame_?id|fid|acc[_ ]?[xyz])$", column)
                ],
                request.timestamp_column or "",
                request.ref_hr_column or "",
                request.ref_spo2_column or "",
                request.accuracy_ref_column or "",
                request.accuracy_online_column or "",
                request.accuracy_comp_column or "",
            ]
            if (request.ref_hr_column or request.ref_spo2_column) or request.accuracy_enabled:
                protected_columns.extend(
                    [
                        request.timestamp_column or "TimeStamp",
                        request.accuracy_online_column or "ALGO_RESULT0",
                        request.accuracy_ref_column
                        or request.ref_hr_column
                        or request.ref_spo2_column
                        or "REF_RESULT0",
                    ]
                )
            csv_handler = CSVHandler(chip_rule)
            if hasattr(csv_handler, "excluded_columns"):
                _, frame = csv_handler.read(
                    path,
                    trim_trailing_zero=True,
                    protected_columns=[column for column in protected_columns if column],
                )
            else:
                _, frame = csv_handler.read(path)
            if frame.empty:
                return (
                    ItemResult(ItemStatus.SKIP, str(path), reason="空文件"),
                    None,
                    None,
                    None,
                    None,
                )
            checker = DataChecker(
                chip_rule, tolerance=request.tolerance, static_min=request.static_min
            )
            get_data_columns = getattr(checker, "_get_data_columns", None)
            get_ipd_columns = getattr(checker, "_get_ipd_columns", None)
            original_data_columns = set(get_data_columns() if get_data_columns else ())
            original_ipd_columns = set(get_ipd_columns() if get_ipd_columns else ())
            file_context = _FileCheckContext.create(path, chip, chip_rule, frame, checker)
            file_context.excluded_zero_data_columns = [
                column
                for column in getattr(csv_handler, "excluded_columns", ())
                if column in original_data_columns
            ]
            file_context.excluded_zero_ipd_columns = [
                column
                for column in getattr(csv_handler, "excluded_columns", ())
                if column in original_ipd_columns
            ]
            mismatch = _rule_mismatch(
                checker,
                file_context.frame,
                checks,
                request.timestamp_column,
                chip,
                request.checks is not None and "acc" in checks,
                request.ref_hr_column if (request.checks is None or "ref" in checks) else None,
                request.ref_spo2_column if (request.checks is None or "ref" in checks) else None,
            )
            if (
                mismatch
                and request.checks is not None
                and len(checks) == 1
                and not request.accuracy_enabled
                and not request.timestamp_column
                and not ({"ref"} & checks)
            ):
                return (
                    ItemResult(
                        ItemStatus.SKIP, str(path), reason=mismatch, category="MISSING_COLUMN"
                    ),
                    None,
                    None,
                    None,
                    None,
                )
            relative_path = _relative_path(path, base)
            scene, name, hand = _scene_for_path(scene_pattern, relative_path)
            report = FileCheckReport(
                file_path=path,
                chip=chip,
                scene=scene,
                name=name,
                hand=hand,
                metric=request.metric,
                inclusive=request.accuracy_inclusive,
                thresholds=request.accuracy_custom_thresholds,
            )
            # Keep the local name for report code readable while all column
            # resolution now goes through the file-scoped context.
            frame = file_context.frame
            if mismatch:
                report.results.append(Finding("输入字段", False, mismatch, status="MISSING"))
            if "range" in checks and (
                not mismatch or file_context.data_columns or file_context.excluded_zero_data_columns
            ):
                report.results.append(checker.check_data_range(frame, request.range_ratio))
            if "frame" in checks and (file_context.frame_column or not mismatch):
                report.results.append(checker.check_frame_completeness(frame, request.frame_ratio))
            if "center" in checks and (
                not mismatch or file_context.data_columns or file_context.excluded_zero_data_columns
            ):
                report.results.append(checker.check_data_centering(frame, request.center_ratio))
            if "agc" in checks and (not mismatch or file_context.agc_columns):
                report.results.append(checker.check_agc_changes(frame))
            timestamp_result = None
            timestamp_intervals = None
            timestamp_error = ""
            if request.timestamp_column and request.timestamp_column in frame:
                timestamp_intervals, timestamp_error = file_context.timestamp_analysis(
                    request.timestamp_column
                )
                timestamp_result = checker.check_timestamp_interval(
                    frame,
                    request.timestamp_column,
                    ratio_tolerance=request.timestamp_ratio,
                    ms_tolerance=request.timestamp_ms,
                    threshold_ratio=request.timestamp_fail_ratio,
                    expected_base_ms=request.timestamp_base_ms,
                    _intervals_ms=timestamp_intervals,
                    _parse_error=timestamp_error,
                )
                report.results.append(timestamp_result)
            ref_enabled = request.checks is None or "ref" in checks
            sample_positions = np.empty(0, dtype=np.int64)
            sampling_online = request.accuracy_online_column or "ALGO_RESULT0"
            sampling_rate = request.ref_sample_rate
            if (
                timestamp_intervals is None
                and timestamp_result
                and timestamp_result.failed
                and request.timestamp_column
                and not timestamp_error
            ):
                from health_tools.core.check_sampling import predict_sample_rate_from_timestamp

                sampling_rate = (
                    predict_sample_rate_from_timestamp(
                        frame, timestamp_column=request.timestamp_column
                    )
                    or sampling_rate
                )
            if not request.timestamp_column and "TimeStamp" in frame:
                timestamp_intervals, _ = file_context.timestamp_analysis("TimeStamp")
            report.evidence = rate_evidence(frame, timestamp_intervals, file_context.frame_column)
            if mismatch:
                report.evidence.update(reason_code="MISSING_COLUMN", reason=mismatch)
            detected = report.evidence["detected_hz"]
            if detected and detected.is_integer():
                sampling_rate = detected
            column = (
                request.ref_hr_column
                or request.ref_spo2_column
                or (request.accuracy_ref_column if request.accuracy_enabled else None)
            )
            if column and column in frame:
                values = pd.to_numeric(frame[column], errors="coerce")
                report.evidence.update(
                    reference_column=column,
                    reference_count=int((np.isfinite(values) & values.ne(0)).sum()),
                    raw_count=len(frame),
                )
            if request.metric == "spo2" or request.ref_spo2_column:
                report.results.append(
                    Finding("血氧金标", True, "暂不评价", status="NOT_APPLICABLE")
                )
            needs_anchor = (ref_enabled and request.ref_hr_column) or request.accuracy_enabled
            needed = [sampling_online, request.timestamp_column or "TimeStamp"]
            if request.accuracy_enabled:
                needed.append(request.accuracy_ref_column or "REF_RESULT0")
            if ref_enabled and request.ref_hr_column:
                needed.append(request.ref_hr_column)
            missing = [col for col in needed if col not in frame]
            if needs_anchor and missing:
                report.evidence.update(
                    reason_code="MISSING_COLUMN", reason="缺少秒采样列: " + ", ".join(missing)
                )
            elif needs_anchor:
                sample_positions = file_context.sample_positions(
                    sample_rate=sampling_rate, online_column=sampling_online
                )
                if not len(sample_positions):
                    report.evidence.update(
                        reason_code="NO_SAMPLE_ANCHOR", reason=f"{sampling_online} 无有效采样起点"
                    )
            evidence_frame = None
            if ref_enabled and request.ref_hr_column and not len(sample_positions):
                report.results.append(
                    Finding("心率金标", False, report.evidence["reason"], status="MISSING")
                )
            if ref_enabled and request.ref_hr_column and len(sample_positions):
                reference_frame = file_context.sample_frame(
                    positions=sample_positions,
                    sample_rate=sampling_rate,
                    timestamp_column=request.timestamp_column or "TimeStamp",
                    ref_column=request.ref_hr_column,
                    online_column=sampling_online,
                    comp_column=request.accuracy_comp_column,
                )
                report.results.append(
                    checker.check_reference_data(
                        reference_frame.rename(columns={"ref": request.ref_hr_column}),
                        request.ref_hr_column,
                        "hr",
                        1.0,
                        request.ref_stale_seconds,
                        request.ref_step_threshold,
                        request.ref_warning_seconds,
                    )
                )
                candidate = report.results[-1]
                if candidate.status == "PASS" and candidate.intervals:
                    candidate.status = "WARNING"
                    candidate.summary = "参考缺失"
                if candidate.status in {"WARNING", "FAIL"}:
                    candidate.status = "WARNING"
                    candidate.passed = True
                    candidate.summary = "待复审：" + candidate.summary
            if (
                "ipd" in checks
                and chip.startswith("gh3036")
                and (not mismatch or (file_context.data_columns and file_context.ipd_columns))
            ):
                ipd_result = checker.check_ipd_conversion(frame, request.ipd_ratio)
                report.results.append(ipd_result)
                if ipd_result.failed:
                    ipd_detail = checker.build_ipd_detail(frame)
                else:
                    ipd_detail = None
            else:
                ipd_detail = None
            if "acc" in checks and (file_context.acc_columns or not mismatch):
                acc = checker.check_acc_anomaly(frame, include_single_axis=request.acc_axis)
                acc.file_path = path
                report.results.append(checker.build_acc_result(acc, request.acc_ratio))
            else:
                acc = None
            collect_events(report, file_context, request, sample_positions, acc)
            excluded = apply_reviews(report, relative_path, reviews)
            if request.accuracy_enabled and not len(sample_positions):
                report.accuracy_result = CheckAccuracyResult(online={"samples": 0})
                report.accuracy_methods = tuple(_resolve_accuracy_methods(request))
            elif request.accuracy_enabled:
                from health_tools.core.check_accuracy import calculate_check_accuracy
                from health_tools.models.rules import CheckAccuracyRule

                accuracy_methods = _resolve_accuracy_methods(request)
                config = CheckAccuracyRule(
                    enabled=True,
                    ref_column=request.accuracy_ref_column or "REF_RESULT0",
                    online_column=request.accuracy_online_column or "ALGO_RESULT0",
                    comp_column=request.accuracy_comp_column,
                    methods=tuple(accuracy_methods),
                    thresholds=tuple(dict(item) for item in request.accuracy_custom_thresholds),
                    inclusive=request.accuracy_inclusive,
                    marks=tuple(request.accuracy_marks),
                )
                if request.metric:
                    # 与 evaluate 同口径，秒采样只用于金标筛查。
                    ref = pd.to_numeric(frame[config.ref_column], errors="coerce")
                    accuracy_frame = frame.loc[ref.notna() & ref.ne(0)]
                else:
                    accuracy_frame = file_context.sample_frame(
                        positions=sample_positions,
                        sample_rate=sampling_rate,
                        timestamp_column=request.timestamp_column or "TimeStamp",
                        ref_column=config.ref_column,
                        online_column=config.online_column,
                        comp_column=config.comp_column,
                    ).rename(
                        columns={
                            "ref": config.ref_column,
                            "online": config.online_column,
                            "comp": config.comp_column or "__comp__",
                        }
                    )
                report.accuracy_result = calculate_check_accuracy(accuracy_frame, config)
                if reviews and request.metric == "hr":
                    keep = np.ones(len(frame), dtype=bool)
                    for start, end in excluded:
                        keep[start:end] = False
                    report.reviewed_accuracy = calculate_check_accuracy(
                        accuracy_frame.loc[frame.index[keep].intersection(accuracy_frame.index)],
                        config,
                    )
                report.accuracy_methods = tuple(accuracy_methods)
            if (
                report.accuracy_result
                and not (report.accuracy_result.online or {}).get("samples")
                and "reason_code" not in report.evidence
            ):
                report.evidence.update(reason_code="NO_VALID_PAIRS", reason="无有效配对")
            reference_abnormal = any(
                result.name in {"心率金标", "血氧金标"} and result.status in {"WARNING", "FAIL"}
                for result in report.results
            )
            if request.reference_detail_output is not None and reference_abnormal:
                evidence_frame = file_context.sample_frame(
                    positions=sample_positions,
                    sample_rate=sampling_rate,
                    timestamp_column=request.timestamp_column or "TimeStamp",
                    ref_column=request.accuracy_ref_column
                    or request.ref_hr_column
                    or request.ref_spo2_column
                    or "REF_RESULT0",
                    online_column=sampling_online,
                    comp_column=request.accuracy_comp_column,
                )
            item = (
                ItemResult(ItemStatus.SKIP, str(path), reason=mismatch, category="MISSING_COLUMN")
                if mismatch
                else ItemResult(ItemStatus.OK, str(path))
            )
            return item, report, acc, ipd_detail, evidence_frame
        except Exception as exc:
            return (
                ItemResult(
                    ItemStatus.FAIL,
                    str(path),
                    reason=classify_exception(exc, REASON_PROCESS_FAILED),
                    detail=format_exception_detail(exc),
                ),
                None,
                None,
                None,
                None,
            )
        finally:
            # 大型 CSV 可能达到数百 MB；任务结束后及时断开局部对象引用，
            # 避免长批次或显式并行处理时已完成文件继续占用内存。
            for name in (
                "frame",
                "file_context",
                "checker",
                "reference_frame",
                "accuracy_frame",
                "evidence_frame",
                "timestamp_intervals",
                "sample_positions",
                "acc",
            ):
                if name == "frame" and "frame" in locals():
                    del frame
                elif name == "file_context" and "file_context" in locals():
                    del file_context
                elif name == "checker" and "checker" in locals():
                    del checker
                elif name == "reference_frame" and "reference_frame" in locals():
                    del reference_frame
                elif name == "accuracy_frame" and "accuracy_frame" in locals():
                    del accuracy_frame
                elif name == "evidence_frame" and "evidence_frame" in locals():
                    del evidence_frame
                elif name == "timestamp_intervals" and "timestamp_intervals" in locals():
                    del timestamp_intervals
                elif name == "sample_positions" and "sample_positions" in locals():
                    del sample_positions
                elif name == "acc" and "acc" in locals():
                    del acc
            gc.collect()

    from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait

    total = len(files)
    ctx.check_cancelled("files", _batch("check", items))
    ctx.emit(ProgressEvent("check", "files", 0, total, "开始"))

    # 限制同时在途的文件任务数量，避免大批量输入一次性创建数千个 Future。
    # 空输入也保留至少一个 worker/window，维持原有边界行为。
    effective_workers = min(request.workers, max(1, total), _MAX_FILE_WORKERS)
    window = max(1, effective_workers * 2)
    executor = ThreadPoolExecutor(max_workers=effective_workers)
    pending: Dict[Future, Tuple[int, Path]] = {}
    file_iter = enumerate(files)

    def submit_available() -> None:
        while len(pending) < window:
            try:
                index, path = next(file_iter)
            except StopIteration:
                break
            pending[executor.submit(check_one, path)] = (index, path)

    submit_available()
    completed_records: Dict[int, Tuple[Path, Any, Any, Any, Any, Any, bool]] = {}

    def completed_batch() -> BatchResult:
        completed_items = list(items)
        completed_items.extend(
            record[1] for _, record in sorted(completed_records.items()) if not record[-1]
        )
        return _batch("check", completed_items)

    try:
        completed = 0
        while pending:
            ctx.check_cancelled("files", completed_batch())
            done, _ = wait(tuple(pending), return_when=FIRST_COMPLETED)
            for future in done:
                index, path = pending.pop(future)
                item, report, acc, ipd_detail, evidence = future.result()
                ignored = _is_failed_check_report(item, path)
                completed += 1
                completed_records[index] = (
                    path,
                    item,
                    report,
                    acc,
                    ipd_detail,
                    evidence,
                    ignored,
                )
                message = "忽略check报告" if ignored else "完成"
                ctx.emit(ProgressEvent("check", "files", completed, total, message, str(path)))
            # 收集已完成任务后再补充窗口，保证待处理 Future 数量有界。
            ctx.check_cancelled("files", completed_batch())
            submit_available()
        ctx.check_cancelled("files", completed_batch())
    except BaseException:
        for future in pending:
            future.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    else:
        executor.shutdown(wait=True)

    # 按输入顺序汇总，避免有界调度改变报告行及证据/明细文件顺序。
    for index in sorted(completed_records):
        path, item, report, acc, ipd_detail, evidence, ignored = completed_records[index]
        if ignored:
            continue
        items.append(item)
        if report is not None:
            reports.append(report)
        if acc is not None:
            acc_reports[path] = acc
        if ipd_detail is not None and not ipd_detail.empty:
            ipd_details[path] = ipd_detail
        if evidence is not None:
            reference_details[path] = evidence
    if not reports and not items:
        return CheckResult(_batch("check", items))
    report_path = request.output_path or (
        target.parent / "check_report.csv" if target.is_file() else target / "check_report.csv"
    )
    rows = _report_rows_for_xlsx(
        reports, acc_reports, base, request.acc_axis, items, request.issue_priority
    )
    compact_rows = _compact_rows_for_xlsx(reports, base)
    refs: Dict[str, List[str]] = {}
    for index, detail_row in enumerate(compact_rows, 1):
        detail_row["明细编号"] = f"D{index}"
        detail_row["metric"] = request.metric or ""
        refs.setdefault(str(detail_row["文件相对路径"]), []).append(f"D{index}")
    leading = (
        "文件名",
        "芯片",
        "execution_status",
        "quality_status",
        "主要异常项",
        "全部异常项",
        "review_status",
        "run_hz",
        "总异常(结果)",
        "reason_code",
        "reason",
    )
    for index, row in enumerate(rows):
        relative = str(row["文件相对路径"])
        row["test_id"] = relative
        if row.get("execution_status") != "completed" and relative not in refs:
            detail_id = f"D{len(compact_rows)+1}"
            refs[relative] = [detail_id]
            compact_rows.append(
                {
                    "文件名": row["文件名"],
                    "文件相对路径": relative,
                    "检查项": "执行状态",
                    "状态": {"partial": "MISSING", "error": "ERROR", "skipped": "NOT_RUN"}.get(
                        str(row["execution_status"]), "NOT_RUN"
                    ),
                    "说明": row.get("reason", ""),
                    "明细编号": detail_id,
                    "metric": request.metric or "",
                }
            )
        rows[index] = row = {**{key: row.get(key, "") for key in leading}, **row}
        row["明细编号"] = ",".join(refs.get(relative, []))
        row["metric"] = request.metric or ""
        try:
            row["sha256"] = digest(base / relative)
        except OSError:
            row["sha256"] = ""
    from health_tools.api.check_evidence import link_preflight

    link_preflight(request.preflight_manifest, rows, request.metric)
    if reviews:
        matched = {
            (_relative_path(report.file_path, base), event["event_id"])
            for report in reports
            for event in report.events
            if "review" in event
        }
        hashes = {row["文件相对路径"]: row["sha256"] for row in rows}
        for key, review in reviews.items():
            if key not in matched or hashes.get(key[0]) != review["sha256"]:
                raise RequestValidationError(f"复审事件或输入 SHA-256 不匹配: {key}")
    if _is_xlsx_report(report_path):
        from health_tools.utils.check_xlsx import write_check_workbook

        write_check_workbook(
            report_path,
            rows,
            compact_rows,
            issue_priority=request.issue_priority,
            accuracy_categories=tuple(mark.category for mark in request.accuracy_marks),
            category_descriptions=_category_descriptions(
                request.issue_priority, request.accuracy_marks
            ),
        )
        compact_report_path = None
        artifacts = [report_path]
    else:
        compact_report_path = _compact_report_path(report_path)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        for dest, records, columns in (
            (report_path, rows, list(dict.fromkeys(k for row in rows for k in row))),
            (compact_report_path, compact_rows, COMPACT_HEADER),
        ):
            with dest.open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.DictWriter(stream, fieldnames=columns)
                writer.writeheader()
                writer.writerows(records)
        artifacts = [report_path, compact_report_path]
    input_paths = {p.resolve() for p in files} if ipd_details else set()
    for path, frame in ipd_details.items():
        detail = (
            report_path.parent
            / Path(_relative_path(path, base)).parent
            / f"ipd_detail_{path.stem}.csv"
        )
        detail.parent.mkdir(parents=True, exist_ok=True)
        if detail.resolve() in input_paths:
            raise RequestValidationError(f"Ipd 明细路径与输入冲突: {detail}")
        frame.to_csv(detail, index=False, encoding="utf-8-sig")
        artifacts.append(detail)
    reference_detail_paths = []
    if request.reference_detail_output is not None:
        detail_root = Path(request.reference_detail_output)
        for source, frame in reference_details.items():
            destination = detail_root / _relative_path(source, base)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                raise RequestValidationError(f"金标证据文件已存在，不覆盖: {destination}")
            frame.to_csv(destination, index=False, encoding="utf-8-sig")
            reference_detail_paths.append(destination)
            artifacts.append(destination)
    summary = report_path.with_name(report_path.stem + "_summary.json")
    events = save_summary(summary, request, rows, compact_rows, reports, base, artifacts)
    artifacts.append(summary)
    return CheckResult(
        _batch("check", items, artifacts),
        summary_path=summary,
        rows=tuple(rows),
        details=tuple(compact_rows),
        events=events,
        report_path=report_path,
        compact_report_path=compact_report_path,
        reference_detail_paths=tuple(reference_detail_paths),
    )
