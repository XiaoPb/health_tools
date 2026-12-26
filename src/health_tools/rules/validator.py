import math
import re
from pathlib import Path
from typing import List, Union, cast

import yaml

from health_tools.utils.columns import expand_columns as _expand_cols


class RuleValidator:
    @staticmethod
    def validate_file(file_path: Path, strict: bool = False) -> List[str]:
        errors = []

        if not file_path.exists():
            return [f"文件不存在: {file_path}"]

        if file_path.suffix not in (".yaml", ".yml"):
            return [f"文件必须是YAML格式: {file_path.suffix}"]

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                rule = yaml.safe_load(f)
        except yaml.YAMLError as e:
            return [f"YAML解析错误: {e}"]

        if not isinstance(rule, dict):
            return ["规则文件必须是一个字典结构"]

        rule_type = RuleValidator._detect_rule_type(file_path)

        if rule_type == "chip":
            errors.extend(RuleValidator._validate_chip_rule(rule, strict))
        elif rule_type == "parse":
            errors.extend(RuleValidator._validate_parse_rule(rule, strict))
        elif rule_type == "classify":
            errors.extend(RuleValidator._validate_classify_rule(rule, strict))
        elif rule_type == "convert":
            errors.extend(RuleValidator._validate_convert_rule(rule, strict))
        elif rule_type == "evaluate":
            errors.extend(RuleValidator._validate_evaluate_rule(rule, strict))
        elif rule_type == "analysis":
            errors.extend(RuleValidator._validate_analysis_rule(rule, strict))
        elif rule_type == "check":
            errors.extend(RuleValidator._validate_check_rule(rule, strict))
        else:
            errors.append("无法识别的规则类型")

        return errors

    @staticmethod
    def validate(rule: object, rule_type: str, strict: bool = False) -> List[str]:
        """校验内存中的规则字典，按规则类型分发。"""
        if not isinstance(rule, dict):
            return ["规则必须是一个字典结构"]

        if rule_type == "chip":
            return RuleValidator._validate_chip_rule(rule, strict)
        elif rule_type == "parse":
            return RuleValidator._validate_parse_rule(rule, strict)
        elif rule_type == "classify":
            return RuleValidator._validate_classify_rule(rule, strict)
        elif rule_type == "convert":
            return RuleValidator._validate_convert_rule(rule, strict)
        elif rule_type == "evaluate":
            return RuleValidator._validate_evaluate_rule(rule, strict)
        elif rule_type == "analysis":
            return RuleValidator._validate_analysis_rule(rule, strict)
        elif rule_type == "check":
            return RuleValidator._validate_check_rule(rule, strict)
        return ["无法识别的规则类型"]

    @staticmethod
    def _detect_rule_type(rule_path: Path) -> str:
        parts = rule_path.parts
        if "chip" in parts:
            return "chip"
        elif "parse" in parts:
            return "parse"
        elif "classify" in parts:
            return "classify"
        elif "convert" in parts:
            return "convert"
        elif "evaluate" in parts:
            return "evaluate"
        elif "analysis" in parts:
            return "analysis"
        elif "check" in parts:
            return "check"
        return "unknown"

    @staticmethod
    def _validate_check_rule(rule: dict, strict: bool) -> List[str]:
        errors: List[str] = []
        allowed = {
            "version",
            "description",
            "chip",
            "checks",
            "tolerance",
            "static_min",
            "ratios",
            "acc_axis",
            "timestamp",
            "reference",
            "scene_regex",
            "accuracy",
            "metric",
            "issue_priority",
        }
        unknown = set(rule) - allowed
        if unknown:
            errors.extend(f"check 规则包含未知字段: {key}" for key in sorted(unknown))

        if "version" not in rule:
            errors.append("缺少 'version' 字段")
        if "chip" in rule and (not isinstance(rule["chip"], str) or not rule["chip"].strip()):
            errors.append("check 规则 'chip' 必须是非空字符串")

        checks = rule.get("checks")
        supported_checks = {"range", "ipd", "frame", "center", "acc", "agc", "ref"}
        if checks is not None:
            if not isinstance(checks, list) or not checks:
                errors.append("check 规则 'checks' 必须是非空列表")
            else:
                normalized_checks = []
                for index, check in enumerate(checks):
                    if not isinstance(check, str) or not check.strip():
                        errors.append(f"checks[{index}] 必须是非空字符串")
                        continue
                    normalized_checks.append(check)
                unknown_checks = set(normalized_checks) - supported_checks
                if unknown_checks:
                    errors.append("check 规则包含未知检查项: " + ", ".join(sorted(unknown_checks)))

        for field in ("tolerance", "static_min"):
            if field in rule and not RuleValidator._is_non_negative_integer(rule[field]):
                errors.append(f"check 规则 '{field}' 必须是非负整数")
        if "acc_axis" in rule and not isinstance(rule["acc_axis"], bool):
            errors.append("check 规则 'acc_axis' 必须是布尔值")

        if "metric" in rule and rule["metric"] not in ("hr", "spo2"):
            errors.append("metric 必须是 hr 或 spo2")
        issue_priority = rule.get("issue_priority")
        supported_issue_priority = {
            "frame_fail",
            "range_fail",
            "acc_fail",
            "timestamp_fail",
            "frame_warning",
            "reference_fail",
            "acc_warning",
            "center_fail",
            "accuracy",
        }
        if issue_priority is not None:
            if not isinstance(issue_priority, list):
                errors.append("issue_priority 必须是列表")
            elif not issue_priority:
                errors.append("issue_priority 必须是非空列表")
            else:
                seen = set()
                for index, item in enumerate(issue_priority):
                    if not isinstance(item, str) or not item.strip():
                        errors.append(f"issue_priority[{index}] 必须是非空字符串")
                        continue
                    if item in seen:
                        errors.append(f"issue_priority 不允许重复: {item}")
                    seen.add(item)
                    if item not in supported_issue_priority:
                        errors.append(f"issue_priority 包含未知项: {item}")

        ratios = rule.get("ratios")
        if ratios is not None:
            if not isinstance(ratios, dict):
                errors.append("check 规则 'ratios' 必须是映射")
            else:
                for name, value in ratios.items():
                    if name not in {"range", "frame", "center", "ipd", "acc"}:
                        errors.append(f"ratios 包含未知字段: {name}")
                    elif (
                        not isinstance(value, (int, float))
                        or isinstance(value, bool)
                        or not math.isfinite(float(value))
                        or value < 0
                    ):
                        errors.append(f"ratios.{name} 必须是非负有限数")

        timestamp = rule.get("timestamp")
        if timestamp is not None:
            if not isinstance(timestamp, dict):
                errors.append("check 规则 'timestamp' 必须是映射")
            else:
                errors.extend(
                    RuleValidator._validate_non_negative_number(
                        timestamp, "ratio", "timestamp.ratio"
                    )
                )
                errors.extend(
                    RuleValidator._validate_non_negative_number(timestamp, "ms", "timestamp.ms")
                )
                errors.extend(
                    RuleValidator._validate_non_negative_number(
                        timestamp, "fail_ratio", "timestamp.fail_ratio"
                    )
                )
                errors.extend(
                    RuleValidator._validate_non_negative_number(
                        timestamp, "base_ms", "timestamp.base_ms"
                    )
                )
                if (
                    "column" in timestamp
                    and timestamp["column"] is not None
                    and (
                        not isinstance(timestamp["column"], str) or not timestamp["column"].strip()
                    )
                ):
                    errors.append("timestamp.column 必须是非空字符串或 null")

        reference = rule.get("reference")
        if reference is not None:
            if not isinstance(reference, dict):
                errors.append("check 规则 'reference' 必须是映射")
            else:
                if "sample_rate" in reference:
                    value = reference["sample_rate"]
                    if (
                        not isinstance(value, (int, float))
                        or isinstance(value, bool)
                        or not math.isfinite(float(value))
                        or float(value) <= 0
                        or not float(value).is_integer()
                    ):
                        errors.append("reference.sample_rate 必须是正整数")
                for name in ("stale_seconds", "step_threshold", "warning_seconds"):
                    errors.extend(
                        RuleValidator._validate_non_negative_number(
                            reference, name, f"reference.{name}"
                        )
                    )
                for name in ("hr_column", "spo2_column"):
                    if (
                        name in reference
                        and reference[name] is not None
                        and (not isinstance(reference[name], str) or not reference[name].strip())
                    ):
                        errors.append(f"reference.{name} 必须是非空字符串或 null")

        accuracy = rule.get("accuracy")
        if accuracy is not None:
            errors.extend(RuleValidator._validate_check_accuracy(accuracy))
        return errors

    @staticmethod
    def _is_non_negative_integer(value: object) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
            and float(value).is_integer()
            and value >= 0
        )

    @staticmethod
    def _validate_non_negative_number(config: dict, key: str, label: str) -> List[str]:
        if key not in config or config[key] is None:
            return []
        value = config[key]
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(float(value))
            or value < 0
        ):
            return [f"{label} 必须是非负有限数或 null"]
        return []

    @staticmethod
    def _validate_check_accuracy(config: object) -> List[str]:
        if not isinstance(config, dict):
            return ["check 规则 'accuracy' 必须是映射"]
        errors = []
        for key in ("enabled", "inclusive"):
            if key in config and not isinstance(config[key], bool):
                errors.append(f"accuracy.{key} 必须是布尔值")
        for key in ("ref_column", "online_column"):
            if key in config and (not isinstance(config[key], str) or not config[key].strip()):
                errors.append(f"accuracy.{key} 必须是非空字符串")
        if (
            "comp_column" in config
            and config["comp_column"] is not None
            and (not isinstance(config["comp_column"], str) or not config["comp_column"].strip())
        ):
            errors.append("accuracy.comp_column 必须是非空字符串或 null")
        methods = config.get("methods")
        known_methods = {
            "std",
            "rmse",
            "mae",
            "mape",
            "bias",
            "within_5",
            "within_10",
            "within_15",
            "correlation",
            "r2",
        }
        if methods is not None:
            if not isinstance(methods, list):
                errors.append("accuracy.methods 必须是列表")
            else:
                for method in methods:
                    if not isinstance(method, str) or (
                        method not in known_methods
                        and not re.fullmatch(r"within_\d+(?:\.\d+)?", method)
                    ):
                        errors.append(f"accuracy.methods 包含未知方法: {method}")

        thresholds = config.get("thresholds", [])
        if not isinstance(thresholds, list):
            errors.append("accuracy.thresholds 必须是列表")
        else:
            for index, threshold in enumerate(thresholds):
                prefix = f"accuracy.thresholds[{index}]"
                if not isinstance(threshold, dict):
                    errors.append(f"{prefix} 必须是映射")
                    continue
                if set(threshold) - {"name", "value", "percent"}:
                    errors.append(f"{prefix} 包含未知字段")
                name = threshold.get("name")
                if not isinstance(name, str) or not name.strip():
                    errors.append(f"{prefix}.name 必须是非空字符串")
                has_value = "value" in threshold
                has_percent = "percent" in threshold
                if has_value == has_percent:
                    errors.append(f"{prefix} 必须且只能提供 value 或 percent")
                key = "value" if has_value else "percent"
                if key in threshold and not RuleValidator._is_positive_finite(threshold[key]):
                    errors.append(f"{prefix}.{key} 必须是有限正数")

        marks = config.get("marks", [])
        if not isinstance(marks, list):
            errors.append("accuracy.marks 必须是列表")
            return errors
        ids = set()
        categories = set()
        safe_category = re.compile(r"^[A-Za-z0-9_-]+$")
        default_methods = {
            "mae",
            "within_5",
            "within_10",
            "within_15",
            "rmse",
            "correlation",
        }
        methods_set = set(methods) if isinstance(methods, list) else default_methods
        threshold_names = {
            t.get("name")
            for t in thresholds
            if isinstance(thresholds, list) and isinstance(t, dict)
        }
        known_metrics = methods_set | {str(name) for name in threshold_names if name}
        operators = {"lt", "lte", "gt", "gte", "diff_gte", "diff_gt", "ratio_lt", "ratio_lte"}
        for index, mark in enumerate(marks):
            prefix = f"marks[{index}]"
            if not isinstance(mark, dict):
                errors.append(f"{prefix} 必须是映射")
                continue
            for field in ("id", "category", "label"):
                if not isinstance(mark.get(field), str) or not mark[field].strip():
                    errors.append(f"{prefix} 缺少有效的 '{field}'")
            has_shorthand = (
                mark.get("left") is not None
                or mark.get("operator") is not None
                or mark.get("threshold") is not None
                or mark.get("right") is not None
            )
            conditions = mark.get("conditions")
            legacy = set(mark) & {"comparison", "metric", "min", "min_gap"}
            if legacy:
                errors.append(f"{prefix} 包含已废弃的旧字段: {', '.join(sorted(legacy))}")
            unknown = set(mark) - {
                "id",
                "left",
                "operator",
                "right",
                "threshold",
                "category",
                "label",
                "match",
                "conditions",
                "comparison",
                "metric",
                "min",
                "min_gap",
            }
            if unknown:
                errors.append(f"{prefix} 包含未知字段: {', '.join(sorted(unknown))}")
            mark_id = mark.get("id")
            category = mark.get("category")
            if isinstance(mark_id, str) and mark_id in ids:
                errors.append(f"{prefix}.id 重复: {mark_id}")
            if isinstance(category, str) and category in categories:
                errors.append(f"{prefix}.category 重复: {category}")
            if isinstance(mark_id, str) and mark_id:
                if not safe_category.fullmatch(mark_id):
                    errors.append(f"{prefix}.id 必须是安全的单段目录名")
                ids.add(mark_id)
            if isinstance(category, str) and category:
                categories.add(category)
                if not safe_category.fullmatch(category):
                    errors.append(f"{prefix}.category 必须是安全的单段目录名")
            if has_shorthand:
                RuleValidator._validate_accuracy_condition(
                    {
                        "left": mark.get("left"),
                        "operator": mark.get("operator"),
                        "threshold": mark.get("threshold"),
                        "right": mark.get("right"),
                    },
                    prefix,
                    known_metrics,
                    operators,
                    errors,
                )
            if conditions is not None:
                if has_shorthand:
                    errors.append(f"{prefix} 不能同时提供 conditions 和 left/operator/threshold")
                if not isinstance(conditions, list) or not conditions:
                    errors.append(f"{prefix}.conditions 必须是非空列表")
                else:
                    for cond_index, condition in enumerate(conditions):
                        cond_prefix = f"{prefix}.conditions[{cond_index}]"
                        RuleValidator._validate_accuracy_condition(
                            condition, cond_prefix, known_metrics, operators, errors
                        )
            elif not has_shorthand:
                errors.append(f"{prefix} 必须提供 conditions 或 left/operator/threshold")
            match = mark.get("match")
            if "match" in mark and match not in {"all", "any"}:
                errors.append(f"{prefix}.match 仅支持: all, any")
        return errors

    @staticmethod
    def _validate_accuracy_condition(
        condition: object,
        prefix: str,
        known_metrics: set,
        operators: set,
        errors: list,
    ) -> None:
        """校验单个准确度条件（简写或组合叶子条件），错误追加到 errors。"""
        if not isinstance(condition, dict):
            errors.append(f"{prefix} 必须是映射")
            return
        unknown = set(condition) - {"left", "operator", "right", "threshold"}
        if unknown:
            errors.append(f"{prefix} 包含未知字段: {', '.join(sorted(unknown))}")
        for field in ("left", "operator"):
            if not isinstance(condition.get(field), str) or not condition[field].strip():
                errors.append(f"{prefix} 缺少有效的 '{field}'")
        if not RuleValidator._is_finite(condition.get("threshold")):
            errors.append(f"{prefix}.threshold 必须是有限数")
        operator = condition.get("operator")
        if operator not in operators:
            errors.append(f"{prefix}.operator 仅支持: {', '.join(sorted(operators))}")
        right = condition.get("right")
        if operator in {"diff_gte", "diff_gt", "ratio_lt", "ratio_lte"} and right is None:
            errors.append(f"{prefix}.right 是二元运算必填项")
        if operator in {"lt", "lte", "gt", "gte"} and right is not None:
            errors.append(f"{prefix}.right 只能用于二元运算")
        for name, path in (("left", condition.get("left")), ("right", right)):
            if path is None:
                continue
            if not isinstance(path, str) or not re.fullmatch(
                r"(?:online|comp)\.[A-Za-z0-9_.-]+", path
            ):
                errors.append(f"{prefix}.{name} 必须是 online.<metric> 或 comp.<metric>")
            elif path.split(".", 1)[1] not in known_metrics:
                errors.append(
                    f"{prefix}.{name} 指标 {path.split('.', 1)[1]} "
                    "未由 accuracy.methods 或 accuracy.thresholds 声明"
                )

    @staticmethod
    def _is_non_negative_finite(value: object) -> bool:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False
        number = float(cast(Union[int, float], value))
        return math.isfinite(number) and number >= 0

    @staticmethod
    def _is_finite(value: object) -> bool:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False
        return math.isfinite(float(value))

    @staticmethod
    def _is_percent(value: object) -> bool:
        return (
            RuleValidator._is_non_negative_finite(value)
            and float(cast(Union[int, float], value)) <= 100
        )

    @staticmethod
    def _is_positive_finite(value: object) -> bool:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False
        number = float(cast(Union[int, float], value))
        return math.isfinite(number) and number > 0

    @staticmethod
    def _validate_chip_rule(rule: dict, strict: bool) -> List[str]:
        errors = []

        if "version" not in rule:
            errors.append("缺少 'version' 字段")

        if "chip" not in rule:
            errors.append("芯片规则缺少 'chip' 字段")

        if "csv" not in rule:
            errors.append("芯片规则缺少 'csv' 字段")
        elif isinstance(rule.get("csv"), dict):
            csv_config = rule["csv"]
            if "header_row" not in csv_config:
                errors.append("csv配置缺少 'header_row' 字段")
            if "data_start_row" not in csv_config:
                errors.append("csv配置缺少 'data_start_row' 字段")

        if "columns" not in rule:
            errors.append("芯片规则缺少 'columns' 字段")
        else:
            columns = RuleValidator._expand_columns(rule["columns"])
            if not columns:
                errors.append("'columns' 字段不能为空")

        return errors

    @staticmethod
    def _validate_parse_rule(rule: dict, strict: bool) -> List[str]:
        errors = []

        if "version" not in rule:
            errors.append("缺少 'version' 字段")

        patterns = rule.get("patterns")
        if patterns is not None:
            if not isinstance(patterns, dict) or not patterns:
                errors.append("解析规则 'patterns' 必须是非空字典")
            else:
                for name, pattern in patterns.items():
                    prefix = f"patterns.{name}"
                    if not isinstance(name, str) or not name.strip():
                        errors.append("解析规则 pattern 名称必须是非空字符串")
                        prefix = "patterns.<invalid>"
                    errors.extend(RuleValidator._validate_parse_pattern(pattern, prefix))
            if strict and "description" not in rule:
                errors.append("[严格模式] 缺少 'description' 字段")
            return errors

        errors.extend(RuleValidator._validate_parse_pattern(rule, "解析规则"))

        if strict and "description" not in rule:
            errors.append("[严格模式] 缺少 'description' 字段")

        return errors

    @staticmethod
    def _validate_parse_pattern(pattern_data: object, prefix: str) -> List[str]:
        errors = []
        if not isinstance(pattern_data, dict):
            return [f"'{prefix}' 必须是字典"]

        regex = pattern_data.get("regex")
        compiled = None
        if not isinstance(regex, str) or not regex:
            if prefix == "解析规则":
                errors.append("解析规则缺少 'regex' 字段")
            else:
                errors.append(f"{prefix} 缺少有效的 'regex' 字段")
        else:
            try:
                compiled = re.compile(regex)
            except re.error as exc:
                errors.append(f"{prefix} 正则表达式错误: {exc}")

        columns_data = pattern_data.get("columns")
        columns = []
        if not isinstance(columns_data, list):
            if prefix == "解析规则":
                errors.append("解析规则缺少 'columns' 字段")
            else:
                errors.append(f"{prefix} 缺少有效的 'columns' 字段")
        else:
            columns = RuleValidator._expand_columns(columns_data)
            if not columns:
                errors.append(f"{prefix} 的 'columns' 字段不能为空")

        if compiled is not None and columns:
            groups = compiled.groups
            if groups == len(columns):
                return errors
            separator = pattern_data.get("separator", ",")
            if groups == 1 and len(columns) > 1:
                if not isinstance(separator, str) or not separator:
                    errors.append(f"{prefix} 使用单捕获组拆分多列时 separator 不能为空")
            else:
                errors.append(f"{prefix} 正则捕获组数量({groups})与列名数量({len(columns)})不匹配")

        return errors

    @staticmethod
    def _validate_classify_rule(
        rule: dict, strict: bool, require_version: bool = True
    ) -> List[str]:
        errors = []

        if require_version and "version" not in rule:
            errors.append("缺少 'version' 字段")

        patterns = rule.get("patterns")
        main_keys = {"filename", "data_columns", "structure", "rules", "extract", "classify"}
        if patterns is not None and not (main_keys & set(rule)):
            errors.extend(RuleValidator._validate_classify_patterns(patterns))
            return errors

        has_simple = isinstance(rule.get("structure"), dict) and bool(rule.get("structure"))
        has_pipeline = isinstance(rule.get("extract"), list) and isinstance(
            rule.get("classify"), list
        )

        if not has_simple and not has_pipeline:
            errors.append("分类规则需要非空 'structure'，或同时提供 'extract'/'classify' 列表")

        extract_items = rule.get("extract")
        if isinstance(extract_items, list):
            for index, item in enumerate(extract_items):
                if not isinstance(item, dict) or not item.get("name") or not item.get("function"):
                    errors.append(f"'extract[{index}]' 需要 name 和 function")
        classify_items = rule.get("classify")
        if isinstance(classify_items, list):
            for index, item in enumerate(classify_items):
                if not isinstance(item, dict) or not item.get("target"):
                    errors.append(f"'classify[{index}]' 需要 target")

        data_columns = rule.get("data_columns")
        if data_columns is not None and not isinstance(data_columns, list):
            errors.append("'data_columns' 必须是列表")
        elif isinstance(data_columns, list):
            for index, item in enumerate(data_columns):
                if not isinstance(item, dict):
                    errors.append(f"'data_columns[{index}]' 必须是字典")

        if strict and has_simple:
            if not isinstance(rule.get("rules"), list):
                errors.append("[严格模式] 缺少 'rules' 字段")

        # 校验 path 字段
        path_cfg = rule.get("path")
        if path_cfg is not None:
            if not isinstance(path_cfg, dict):
                errors.append("'path' 必须是字典")
            else:
                path_regex = path_cfg.get("regex")
                if not isinstance(path_regex, str) or not path_regex:
                    errors.append("path 缺少有效的 'regex' 字段")
                else:
                    try:
                        re.compile(path_regex)
                    except re.error as exc:
                        errors.append(f"path 正则表达式错误: {exc}")
                fields = path_cfg.get("fields")
                if fields is not None and not isinstance(fields, list):
                    errors.append("path 'fields' 必须是列表")

        # 校验 filters 字段
        filters_cfg = rule.get("filters")
        if filters_cfg is not None:
            if not isinstance(filters_cfg, dict):
                errors.append("'filters' 必须是字典")
            else:
                for key in ("min_rows", "min_size_kb"):
                    if key in filters_cfg:
                        value = filters_cfg[key]
                        if not isinstance(value, (int, float)) or value < 0:
                            errors.append(f"filters.{key} 必须是非负数")

        # 校验 rename 字段
        rename_cfg = rule.get("rename")
        if rename_cfg is not None and not isinstance(rename_cfg, str):
            errors.append("'rename' 必须是字符串")

        return errors

    @staticmethod
    def _validate_classify_patterns(patterns: object) -> List[str]:
        if not isinstance(patterns, dict) or not patterns:
            return ["分类关键词库 'patterns' 必须是非空字典"]
        errors = []
        for name, values in patterns.items():
            if not isinstance(name, str) or not name.strip():
                errors.append("分类关键词库 patterns 的名称必须是非空字符串")
            if not isinstance(values, list) or not values:
                errors.append(f"patterns.{name} 必须是非空字符串列表")
                continue
            if any(not isinstance(value, str) or not value.strip() for value in values):
                errors.append(f"patterns.{name} 必须只包含非空字符串")
        return errors

    @staticmethod
    def _validate_convert_rule(rule: dict, strict: bool) -> List[str]:
        errors = []

        if "version" not in rule:
            errors.append("缺少 'version' 字段")

        has_mapping = "column_mapping" in rule and isinstance(rule.get("column_mapping"), dict)
        has_source_target = "source_columns" in rule and "target_columns" in rule

        if not has_mapping and not has_source_target:
            errors.append(
                "转换规则需要提供 'column_mapping' 或同时提供 " "'source_columns'/'target_columns'"
            )

        if has_source_target:
            src_cols = RuleValidator._expand_columns(rule["source_columns"])
            tgt_cols = RuleValidator._expand_columns(rule["target_columns"])
            if len(src_cols) != len(tgt_cols):
                errors.append(f"源列数({len(src_cols)})与目标列数({len(tgt_cols)})不匹配")

        extra_source = rule.get("extra_source")
        if extra_source is not None:
            if isinstance(extra_source, list):
                for index, item in enumerate(extra_source):
                    if not isinstance(item, dict):
                        errors.append(f"'extra_source[{index}]' 必须是字典")
                    else:
                        errors.extend(
                            RuleValidator._validate_extra_source_config(
                                item, f"extra_source[{index}]"
                            )
                        )
            elif isinstance(extra_source, dict):
                errors.extend(
                    RuleValidator._validate_extra_source_config(extra_source, "extra_source")
                )
            else:
                errors.append("'extra_source' 必须是字典或列表")

        split = rule.get("split")
        if split is not None:
            if not isinstance(split, dict):
                errors.append("'split' 必须是字典")
            else:
                errors.extend(RuleValidator._validate_split_config(split))

        classify = rule.get("classify")
        if classify is not None:
            errors.extend(RuleValidator._validate_convert_classify_config(classify, strict))

        return errors

    @staticmethod
    def _validate_convert_classify_config(config: object, strict: bool) -> List[str]:
        """convert 规则内联 classify 块：与 classify 规则同构，但不要求 version。"""
        if not isinstance(config, dict):
            return ["'classify' 必须是字典"]
        return RuleValidator._validate_classify_rule(config, strict=strict, require_version=False)

    @staticmethod
    def _validate_split_config(config: dict) -> List[str]:
        errors = []
        modes = [key for key in ("by_column", "by_size", "by_time") if key in config]
        if len(modes) != 1:
            errors.append("'split' 需要且仅需要 by_column/by_size/by_time 之一")
        if "by_column" in config:
            if not isinstance(config["by_column"], str) or not config["by_column"].strip():
                errors.append("'split.by_column' 必须是非空字符串")
            if "column_value" in config and (
                not isinstance(config["column_value"], (int, float))
                or isinstance(config["column_value"], bool)
            ):
                errors.append("'split.column_value' 必须是数字")
        if "column_direction" in config:
            direction = config["column_direction"]
            if not isinstance(direction, str) or direction not in {
                "increasing",
                "decreasing",
            }:
                errors.append("'split.column_direction' 必须是 increasing 或 decreasing")
            if "by_column" not in config:
                errors.append("'split.column_direction' 仅在 by_column 模式下有效")
        if "by_size" in config and (
            not isinstance(config["by_size"], int)
            or isinstance(config["by_size"], bool)
            or config["by_size"] <= 0
        ):
            errors.append("'split.by_size' 必须是正整数")
        if "by_time" in config:
            if (
                not isinstance(config["by_time"], (int, float))
                or isinstance(config["by_time"], bool)
                or config["by_time"] <= 0
            ):
                errors.append("'split.by_time' 必须是正数")
            if not isinstance(config.get("time_column"), str) or not config["time_column"].strip():
                errors.append("'split.by_time' 需要非空 'time_column'")
        if "time_column" in config and "by_time" not in config:
            errors.append("'split.time_column' 仅在 by_time 模式下有效")
        if "column_value" in config and "by_column" not in config:
            errors.append("'split.column_value' 仅在 by_column 模式下有效")
        unknown = set(config) - {
            "by_column",
            "column_value",
            "column_direction",
            "by_size",
            "by_time",
            "time_column",
        }
        if unknown:
            errors.append(f"'split' 包含未知字段: {', '.join(sorted(unknown))}")
        return errors

    @staticmethod
    def _validate_evaluate_rule(rule: dict, strict: bool) -> List[str]:
        errors = []
        if rule.get("type") not in {"hr", "spo2"}:
            errors.append("评估规则 'type' 必须是 hr 或 spo2")
        for key in ("ref_column", "pred_column"):
            if not isinstance(rule.get(key), str) or not rule.get(key):
                errors.append(f"评估规则缺少有效的 '{key}' 字段")
        if "methods" in rule and not isinstance(rule.get("methods"), list):
            errors.append("评估规则 'methods' 必须是列表")
        if strict and "description" not in rule:
            errors.append("[严格模式] 缺少 'description' 字段")
        return errors

    @staticmethod
    def _validate_analysis_rule(rule: dict, strict: bool) -> List[str]:
        if rule.get("type") == "hrv":
            return RuleValidator._validate_hrv_analysis_rule(rule, strict)

        errors = []
        if "version" not in rule:
            errors.append("缺少 'version' 字段")
        if rule.get("type") not in {"hr", "spo2", "other"}:
            errors.append("分析规则 'type' 必须是 hr、spo2、other 或 hrv")
        if not isinstance(rule.get("columns"), dict):
            errors.append("分析规则缺少有效的 'columns' 映射")
        if not isinstance(rule.get("detectors"), list) or not rule.get("detectors"):
            errors.append("分析规则 'detectors' 必须是非空列表")
        if not isinstance(rule.get("thresholds", {}), dict):
            errors.append("分析规则 'thresholds' 必须是映射")
        causes = rule.get("causes")
        if not isinstance(causes, list) or not causes:
            errors.append("分析规则 'causes' 必须是非空列表")
        else:
            for index, cause in enumerate(causes):
                prefix = f"causes[{index}]"
                if not isinstance(cause, dict):
                    errors.append(f"{prefix} 必须是映射")
                    continue
                if not cause.get("id") or not cause.get("title"):
                    errors.append(f"{prefix} 需要 id 和 title")
                if cause.get("origin") not in {"raw", "reference", "algorithm"}:
                    errors.append(f"{prefix}.origin 必须是 raw、reference 或 algorithm")
                if not isinstance(cause.get("when"), dict):
                    errors.append(f"{prefix}.when 必须是结构化条件")
                if cause.get("origin") == "algorithm" and cause.get("actions"):
                    errors.append(f"{prefix} 算法原因不能提供 actions")
        if strict and "description" not in rule:
            errors.append("[严格模式] 缺少 'description' 字段")
        return errors

    HRV_SOURCE_FORMATS = {"csv", "chip", "log"}
    HRV_METRICS = {
        "mae",
        "abs_rmssd_diff",
        "rmssd_device",
        "rmssd_polar",
        "mae_before",
        "abs_rmssd_diff_before",
        "artifact_ratio",
        "n",
    }
    HRV_OPERATORS = {"<", "<=", ">", ">=", "==", "!="}

    @staticmethod
    def _validate_hrv_analysis_rule(rule: dict, strict: bool) -> List[str]:
        """校验 type=hrv 的分析规则：输入声明、达标标准与算法参数。"""
        errors: List[str] = []
        if "version" not in rule:
            errors.append("缺少 'version' 字段")

        inputs = rule.get("inputs")
        if not isinstance(inputs, dict):
            errors.append("HRV 规则缺少有效的 'inputs' 映射")
        else:
            mode = inputs.get("mode", "prealigned")
            if mode not in {"prealigned", "separate"}:
                errors.append("inputs.mode 必须是 prealigned 或 separate")
            if mode == "prealigned":
                path_regex = inputs.get("path_regex")
                name_group = inputs.get("name_group", "name")
                if not isinstance(path_regex, str) or not path_regex.strip():
                    errors.append("inputs.path_regex 必须是非空字符串")
                else:
                    try:
                        compiled = re.compile(path_regex)
                    except re.error as exc:
                        errors.append(f"inputs.path_regex 正则错误: {exc}")
                    else:
                        if isinstance(name_group, str) and name_group not in compiled.groupindex:
                            errors.append(f"inputs.path_regex 缺少命名捕获组 '{name_group}'")
                for key in ("device_column", "polar_column"):
                    if not isinstance(inputs.get(key), str) or not inputs.get(key, "").strip():
                        errors.append(f"inputs.{key} 必须是非空字符串")
                if "use_polar_base" in inputs and not isinstance(inputs["use_polar_base"], bool):
                    errors.append("inputs.use_polar_base 必须是布尔值")
            else:
                pair_key = inputs.get("pair_key", "name")
                if not isinstance(pair_key, str) or not pair_key.strip():
                    errors.append("inputs.pair_key 必须是非空字符串")
                for side in ("device", "polar"):
                    raw = inputs.get(side)
                    if isinstance(raw, dict):
                        items = [raw]
                    elif isinstance(raw, list) and raw:
                        items = raw
                    else:
                        errors.append(f"inputs.{side} 必须是映射或非空列表")
                        continue
                    for index, spec in enumerate(items):
                        prefix = f"inputs.{side}[{index}]"
                        if not isinstance(spec, dict):
                            errors.append(f"{prefix} 必须是映射")
                            continue
                        errors.extend(RuleValidator._validate_hrv_source(spec, prefix))
                        path_regex = spec.get("path_regex")
                        if isinstance(path_regex, str):
                            try:
                                compiled = re.compile(path_regex)
                            except re.error:
                                continue
                            if isinstance(pair_key, str) and pair_key not in compiled.groupindex:
                                errors.append(f"{prefix}.path_regex 缺少配对捕获组 '{pair_key}'")

        criteria = rule.get("criteria")
        if not isinstance(criteria, list) or not criteria:
            errors.append("HRV 规则 'criteria' 必须是非空列表")
        else:
            for index, criterion in enumerate(criteria):
                prefix = f"criteria[{index}]"
                if not isinstance(criterion, dict):
                    errors.append(f"{prefix} 必须是映射")
                    continue
                metric = criterion.get("metric")
                if metric not in RuleValidator.HRV_METRICS:
                    errors.append(
                        f"{prefix}.metric 仅支持: " + ", ".join(sorted(RuleValidator.HRV_METRICS))
                    )
                operator = criterion.get("op")
                if operator not in RuleValidator.HRV_OPERATORS:
                    errors.append(
                        f"{prefix}.op 仅支持: " + ", ".join(sorted(RuleValidator.HRV_OPERATORS))
                    )
                if not RuleValidator._is_finite(criterion.get("threshold")):
                    errors.append(f"{prefix}.threshold 必须是有限数")
                ratio = criterion.get("pass_ratio", 1.0)
                if (
                    not isinstance(ratio, (int, float))
                    or isinstance(ratio, bool)
                    or not math.isfinite(float(ratio))
                    or float(ratio) < 0
                    or float(ratio) > 100
                ):
                    errors.append(f"{prefix}.pass_ratio 必须是 0~1 或 0~100 的数值")
                label = criterion.get("label")
                if label is not None and (not isinstance(label, str) or not label.strip()):
                    errors.append(f"{prefix}.label 必须是非空字符串")

        alignment = rule.get("alignment")
        if alignment is not None:
            if not isinstance(alignment, dict):
                errors.append("HRV 规则 'alignment' 必须是映射")
            else:
                errors.extend(
                    RuleValidator._validate_hrv_positive_integer(
                        alignment, "segment_beats", "alignment.segment_beats"
                    )
                )
                errors.extend(
                    RuleValidator._validate_hrv_positive_integer(
                        alignment, "lag_range", "alignment.lag_range"
                    )
                )
                errors.extend(
                    RuleValidator._validate_non_negative_number(
                        alignment, "continuity_penalty", "alignment.continuity_penalty"
                    )
                )
                errors.extend(
                    RuleValidator._validate_non_negative_number(
                        alignment, "mae_bad_ms", "alignment.mae_bad_ms"
                    )
                )
                for key in ("clean", "trim"):
                    if key in alignment and not isinstance(alignment[key], bool):
                        errors.append(f"alignment.{key} 必须是布尔值")

        artifacts = rule.get("artifacts")
        if artifacts is not None:
            if not isinstance(artifacts, dict):
                errors.append("HRV 规则 'artifacts' 必须是映射")
            else:
                if "enabled" in artifacts and not isinstance(artifacts["enabled"], bool):
                    errors.append("artifacts.enabled 必须是布尔值")
                errors.extend(
                    RuleValidator._validate_non_negative_number(
                        artifacts, "residual_ms", "artifacts.residual_ms"
                    )
                )
                for key in ("use_residual", "use_missed", "use_extra", "use_ectopic"):
                    if key in artifacts and not isinstance(artifacts[key], bool):
                        errors.append(f"artifacts.{key} 必须是布尔值")

        reports = rule.get("reports")
        if reports is not None:
            if not isinstance(reports, dict):
                errors.append("HRV 规则 'reports' 必须是映射")
            else:
                for key in ("xlsx", "ppt", "charts"):
                    if key in reports and not isinstance(reports[key], bool):
                        errors.append(f"reports.{key} 必须是布尔值")

        if strict and "description" not in rule:
            errors.append("[严格模式] 缺少 'description' 字段")
        return errors

    @staticmethod
    def _validate_hrv_source(spec: dict, prefix: str) -> List[str]:
        """校验设备或 Polar 单侧输入声明。"""
        errors: List[str] = []
        source_format = spec.get("format", "csv")
        if source_format not in RuleValidator.HRV_SOURCE_FORMATS:
            errors.append(
                f"{prefix}.format 仅支持: " + ", ".join(sorted(RuleValidator.HRV_SOURCE_FORMATS))
            )
        path_regex = spec.get("path_regex")
        if not isinstance(path_regex, str) or not path_regex.strip():
            errors.append(f"{prefix}.path_regex 必须是非空字符串")
        else:
            try:
                re.compile(path_regex)
            except re.error as exc:
                errors.append(f"{prefix}.path_regex 正则错误: {exc}")
        for key in (
            "chip",
            "rri_name",
            "valid_column",
            "frame_column",
            "rri_column",
            "parse_rule",
            "delimiter",
            "encoding",
            "contact_column",
        ):
            value = spec.get(key)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                errors.append(f"{prefix}.{key} 必须是非空字符串")
        rri_columns = spec.get("rri_columns")
        if rri_columns is not None:
            if not isinstance(rri_columns, list) or not rri_columns:
                errors.append(f"{prefix}.rri_columns 必须是非空列表")
            elif any(not isinstance(item, str) or not item.strip() for item in rri_columns):
                errors.append(f"{prefix}.rri_columns 只能包含非空字符串")
        columns = spec.get("columns")
        if columns is not None:
            if not isinstance(columns, list) or not columns:
                errors.append(f"{prefix}.columns 必须是非空列表")
            elif any(not isinstance(item, str) or not item.strip() for item in columns):
                errors.append(f"{prefix}.columns 只能包含非空字符串")
        contact_values = spec.get("contact_values")
        if contact_values is not None:
            if not isinstance(contact_values, list) or any(
                not isinstance(item, str) for item in contact_values
            ):
                errors.append(f"{prefix}.contact_values 必须是字符串列表")
        sample_rate = spec.get("sample_rate")
        if sample_rate is not None:
            if (
                not isinstance(sample_rate, (int, float))
                or isinstance(sample_rate, bool)
                or not math.isfinite(float(sample_rate))
                or float(sample_rate) <= 0
            ):
                errors.append(f"{prefix}.sample_rate 必须是有限正数")
        phase = spec.get("phase")
        if phase is not None and (
            not isinstance(phase, int) or isinstance(phase, bool) or phase < 0
        ):
            errors.append(f"{prefix}.phase 必须是非负整数")
        if phase is not None and sample_rate is None:
            errors.append(f"{prefix}.phase 需要同时配置 sample_rate")
        for key in ("header_row", "data_start_row"):
            value = spec.get(key)
            if value is not None and (
                not isinstance(value, int) or isinstance(value, bool) or value < 1
            ):
                errors.append(f"{prefix}.{key} 必须是正整数")
        parse_block = spec.get("parse")
        parse_rule = spec.get("parse_rule")
        regex = spec.get("regex")
        if source_format != "log" and (
            parse_block is not None or parse_rule is not None or regex is not None
        ):
            errors.append(f"{prefix} 仅 log 格式支持 parse、parse_rule 或 regex")
        if source_format == "chip":
            if not spec.get("chip"):
                errors.append(f"{prefix}.chip 是 chip 格式的必填项")
        elif source_format == "csv":
            if not spec.get("rri_name") and not rri_columns:
                errors.append(f"{prefix} 必须提供 rri_name 或 rri_columns")
        elif source_format == "log":
            parse_modes = sum(
                [
                    parse_block is not None,
                    bool(parse_rule),
                    bool(regex),
                ]
            )
            if parse_modes != 1:
                errors.append(
                    f"{prefix} 的 log 格式必须且只能提供 parse、parse_rule 或 regex+columns 之一"
                )
            if parse_block is not None:
                if not isinstance(parse_block, dict):
                    errors.append(f"{prefix}.parse 必须是映射")
                else:
                    errors.extend(
                        RuleValidator._validate_parse_pattern(parse_block, f"{prefix}.parse")
                    )
            elif regex is not None and not parse_rule:
                errors.extend(
                    RuleValidator._validate_parse_pattern(
                        {"regex": regex, "columns": columns}, prefix
                    )
                )
            if not spec.get("rri_column"):
                errors.append(f"{prefix}.rri_column 是 log 格式的必填项")
        rr_min = spec.get("rr_min_ms")
        rr_max = spec.get("rr_max_ms")
        for key, value in (("rr_min_ms", rr_min), ("rr_max_ms", rr_max)):
            if value is not None and (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not math.isfinite(float(value))
                or float(value) <= 0
            ):
                errors.append(f"{prefix}.{key} 必须是有限正数")
        if isinstance(rr_min, (int, float)) and isinstance(rr_max, (int, float)):
            if float(rr_min) >= float(rr_max):
                errors.append(f"{prefix}.rr_min_ms 必须小于 rr_max_ms")
        return errors

    @staticmethod
    def _validate_hrv_positive_integer(config: dict, key: str, label: str) -> List[str]:
        if key not in config or config[key] is None:
            return []
        value = config[key]
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(float(value))
            or not float(value).is_integer()
            or float(value) <= 0
        ):
            return [f"{label} 必须是正整数"]
        return []

    @staticmethod
    def _validate_extra_source_config(config: dict, prefix: str) -> List[str]:
        errors = []
        if "column_mapping" in config and not isinstance(config.get("column_mapping"), dict):
            errors.append(f"'{prefix}.column_mapping' 必须是字典")
        for key in ("required_columns", "any_required_columns"):
            if key in config and not isinstance(config.get(key), list):
                errors.append(f"'{prefix}.{key}' 必须是列表")
        align = config.get("align")
        if align is not None:
            if not isinstance(align, dict):
                errors.append(f"'{prefix}.align' 必须是字典")
            elif not align.get("left_on") or not align.get("right_on"):
                errors.append(f"'{prefix}.align' 需要同时提供 'left_on' 和 'right_on'")
        return errors

    @staticmethod
    def _expand_columns(columns: list) -> list:
        return _expand_cols([str(c) for c in columns])
