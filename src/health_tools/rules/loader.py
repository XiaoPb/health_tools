from pathlib import Path
from typing import Any, Dict, List, Optional, Set, cast

import yaml

from health_tools.config import get_user_rules_dir
from health_tools.models.rules import (
    AccuracyConditionRule,
    AccuracyMarkRule,
    AnalysisRule,
    CheckAccuracyRule,
    CheckRule,
    ChipRule,
    ClassifyRule,
    ConvertRule,
    DataColumn,
    EvaluateRule,
    ParsePattern,
    ParseRule,
    normalize_check_issue_priority,
)
from health_tools.utils.columns import expand_columns as _expand_columns


def _build_accuracy_mark(mark: dict) -> AccuracyMarkRule:
    """根据 mark 字典构建 AccuracyMarkRule（简写或组合条件）。"""
    conditions = None
    if mark.get("conditions") is not None:
        conditions = tuple(
            AccuracyConditionRule(
                left=str(condition["left"]),
                operator=str(condition["operator"]),
                right=(str(condition["right"]) if condition.get("right") is not None else None),
                threshold=float(condition["threshold"]),
            )
            for condition in mark["conditions"]
        )
    return AccuracyMarkRule(
        id=str(mark["id"]),
        left=str(mark["left"]) if mark.get("left") is not None else None,
        operator=str(mark["operator"]) if mark.get("operator") is not None else None,
        threshold=float(mark["threshold"]) if mark.get("threshold") is not None else None,
        right=str(mark["right"]) if mark.get("right") is not None else None,
        category=str(mark["category"]),
        label=str(mark["label"]),
        match=str(mark["match"]) if mark.get("match") is not None else "all",
        conditions=conditions or (),
    )


class RuleLoader:
    _builtin_rules_path: Optional[Path] = None

    @classmethod
    def get_builtin_rules_path(cls) -> Path:
        if cls._builtin_rules_path is None:
            # 包内规则目录（wheel 安装后可用）
            pkg_rules = Path(__file__).parent.parent / "rules"
            if pkg_rules.exists() and any(pkg_rules.glob("*/*.yaml")):
                cls._builtin_rules_path = pkg_rules
            else:
                # 开发模式：项目根目录的 rules/
                project_rules = Path(__file__).parent.parent.parent.parent / "rules"
                if project_rules.exists():
                    cls._builtin_rules_path = project_rules
                else:
                    cls._builtin_rules_path = pkg_rules
        return cls._builtin_rules_path

    @classmethod
    def _resolve_rule_path(cls, rule_file: str, rule_type: str) -> Path:
        rule_path = Path(rule_file)
        if not rule_path.is_absolute():
            user_rules_dir = get_user_rules_dir()
            if user_rules_dir:
                user_path = user_rules_dir / rule_type / rule_file
                if user_path.exists():
                    return user_path
            builtin_path = cls.get_builtin_rules_path() / rule_type / rule_file
            if builtin_path.exists():
                rule_path = builtin_path
        return rule_path

    @classmethod
    def _load_yaml(cls, file_path: Path) -> Dict[str, Any]:
        with open(file_path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    @classmethod
    def _merge_dicts(cls, base: Dict, override: Dict) -> Dict:
        result = base.copy()
        for key, value in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = cls._merge_dicts(result[key], value)
            else:
                result[key] = value
        return result

    @classmethod
    def load_parse_rule(cls, rule_file: str) -> ParseRule:
        rule_path = cls._resolve_rule_path(rule_file, "parse")
        data = cls._load_yaml(rule_path)

        patterns = {}
        for name, pat_data in data.get("patterns", {}).items():
            patterns[name] = ParsePattern(
                regex=pat_data.get("regex", ""),
                columns=pat_data.get("columns", []),
                separator=pat_data.get("separator", ","),
            )

        return ParseRule(
            regex=data.get("regex", ""),
            columns=data.get("columns", []),
            description=data.get("description", ""),
            separator=data.get("separator", ","),
            chip=data.get("chip") or data.get("target_chip"),
            patterns=patterns,
        )

    @classmethod
    def load_chip_rule(cls, chip_name: str) -> ChipRule:
        rule_file = f"{chip_name}.yaml"
        rule_path = cls._resolve_rule_path(rule_file, "chip")

        if not rule_path.exists():
            available: Set[str] = set()
            chip_dir = cls.get_builtin_rules_path() / "chip"
            if chip_dir.exists():
                available.update(f.stem for f in chip_dir.glob("*.yaml"))
            user_rules_dir = get_user_rules_dir()
            if user_rules_dir:
                user_chip_dir = user_rules_dir / "chip"
                if user_chip_dir.exists():
                    available.update(f.stem for f in user_chip_dir.glob("*.yaml"))
            supported = ", ".join(sorted(available)) if available else "无"
            raise FileNotFoundError(f"不支持的芯片型号: {chip_name}。当前支持: {supported}")

        data = cls._load_yaml(rule_path)

        return ChipRule(
            chip=data.get("chip", chip_name),
            csv=data.get("csv", {}),
            columns=data.get("columns", []),
            version=data.get("version", "1.0"),
            factory_columns=data.get("factory_columns", []),
            factory_config=data.get("factory_config", {}),
            chip_info=data.get("chip_info", {}),
            gain_tia_map=data.get("gain_tia_map", {}),
            hr_ref_column=data.get("hr_ref_column", {}),
            spo_ref_column=data.get("spo_ref_column", {}),
            acc_columns=data.get("acc_columns", {}),
            frame_column=data.get("frame_column", ""),
            check_columns=data.get("check_columns", {}),
        )

    @classmethod
    def load_classify_rule(
        cls,
        rule_file: str,
        extend_files: Optional[List[str]] = None,
    ) -> ClassifyRule:
        rule_path = cls._resolve_rule_path(rule_file, "classify")
        data = cls._load_yaml(rule_path)

        if "extends" in data:
            extends_path = cls._resolve_rule_path(data["extends"], "classify")
            extends_data = cls._load_yaml(extends_path)
            data = cls._merge_dicts(extends_data, data)

        if extend_files:
            for extend_file in extend_files:
                extend_path = cls._resolve_rule_path(extend_file, "classify")
                extend_data = cls._load_yaml(extend_path)
                if "patterns" in extend_data:
                    if "extract" not in data:
                        data["extract"] = []
                    for extract_item in data.get("extract", []):
                        if "params" in extract_item and "patterns" in extract_item["params"]:
                            extract_item["params"]["patterns"].update(extend_data["patterns"])

        return cls.build_classify_rule(data)

    @classmethod
    def build_classify_rule(cls, data: Dict[str, Any]) -> ClassifyRule:
        extract_rules = []
        for extract_item in data.get("extract", []):
            extract_rules.append(
                {
                    "name": extract_item.get("name", ""),
                    "function": extract_item.get("function", ""),
                    "params": extract_item.get("params", {}),
                }
            )

        classify_rules = data.get("classify", [])

        accuracy_config = data.get("accuracy", {})

        data_columns = []
        for col_data in data.get("data_columns", []):
            data_columns.append(
                DataColumn(
                    name=col_data.get("name", ""),
                    type=col_data.get("type", "string"),
                    column=col_data.get("column"),
                    column_index=col_data.get("column_index"),
                    source=col_data.get("source", "data"),
                    ranges=col_data.get("ranges", {}),
                    values=col_data.get("values", []),
                    match=col_data.get("match", {}),
                    regex=col_data.get("regex"),
                    group=col_data.get("group"),
                    compute=col_data.get("compute"),
                )
            )

        return ClassifyRule(
            filename=data.get("filename", {}),
            path=data.get("path", {}),
            data_columns=data_columns,
            structure=data.get("structure", {}),
            rules=data.get("rules", []),
            default=data.get("default", "unclassified"),
            extract=extract_rules,
            classify_rules=classify_rules,
            accuracy=accuracy_config,
            rename=data.get("rename"),
            filters=data.get("filters", {}),
        )

    @classmethod
    def load_convert_rule(cls, rule_file: str) -> ConvertRule:
        rule_path = cls._resolve_rule_path(rule_file, "convert")
        data = cls._load_yaml(rule_path)

        return ConvertRule(
            source_columns=data.get("source_columns", []),
            target_columns=data.get("target_columns", []),
            computed=data.get("computed", {}),
            target_chip=data.get("target_chip"),
            description=data.get("description", ""),
            column_mapping=data.get("column_mapping", {}),
            forward_fill=data.get("forward_fill", []),
            expand_repeat=data.get("expand_repeat", {}),
            csv=data.get("csv", {}),
            extra_source=data.get("extra_source", {}),
            split=data.get("split") or {},
            classify=data.get("classify") or {},
        )

    @classmethod
    def load_patterns(cls, patterns_file: str) -> Dict[str, List[str]]:
        patterns_path = cls._resolve_rule_path(patterns_file, "classify")
        data = cls._load_yaml(patterns_path)
        return cast(Dict[str, List[str]], data.get("patterns", {}))

    @classmethod
    def expand_columns(cls, columns: List[str]) -> List[str]:
        return _expand_columns(columns)

    @classmethod
    def load_evaluate_rule(cls, rule_file: str) -> EvaluateRule:
        rule_path = cls._resolve_rule_path(rule_file, "evaluate")
        data = cls._load_yaml(rule_path)

        return EvaluateRule(
            type=data.get("type", "hr"),
            ref_column=data.get("ref_column", "REF_RESULT0"),
            pred_column=data.get("pred_column", "ALGO_RESULT0"),
            anomaly=data.get("anomaly", {}),
            classify=data.get("classify", {}),
            classify_rule=data.get("classify_rule"),
            methods=data.get("methods", []),
            thresholds=data.get("thresholds", []),
            first_output_time=data.get("first_output_time", False),
            default_category=data.get("default_category", "other"),
            description=data.get("description", ""),
        )

    @classmethod
    def load_analysis_rule(cls, rule_file: str) -> AnalysisRule:
        rule_path = cls._resolve_rule_path(rule_file, "analysis")
        data = cls._load_yaml(rule_path)
        return AnalysisRule(
            type=data.get("type", "hr"),
            columns=data.get("columns", {}),
            detectors=data.get("detectors", []),
            thresholds=data.get("thresholds", {}),
            causes=data.get("causes", []),
            sampling=data.get("sampling", {}),
            offline=data.get("offline", {}),
            description=data.get("description", ""),
            inputs=data.get("inputs") or {},
            criteria=data.get("criteria") or [],
            alignment=data.get("alignment") or {},
            artifacts=data.get("artifacts") or {},
            reports=data.get("reports") or {},
        )

    @classmethod
    def load_check_rule(cls, rule_file: str) -> CheckRule:
        """加载并规范化 check 规则。"""
        rule_path = cls._resolve_rule_path(rule_file, "check")
        data = cls._load_yaml(rule_path)

        from health_tools.rules.validator import RuleValidator

        errors = RuleValidator.validate(data, "check")
        if errors:
            raise ValueError("check 规则无效: " + "；".join(errors))

        values = {
            key: value
            for key, value in data.items()
            if key not in {"version", "description", "chip", "accuracy", "issue_priority"}
        }
        accuracy_data = data.get("accuracy") or {}
        marks = tuple(_build_accuracy_mark(mark) for mark in accuracy_data.get("marks", []))
        accuracy = CheckAccuracyRule(
            enabled=bool(accuracy_data.get("enabled", False)),
            ref_column=str(accuracy_data.get("ref_column", "REF_RESULT0")),
            online_column=str(accuracy_data.get("online_column", "ALGO_RESULT0")),
            comp_column=accuracy_data.get("comp_column", "COMP_RESULT0"),
            methods=tuple(
                str(method)
                for method in accuracy_data.get(
                    "methods",
                    (
                        "mae",
                        "within_5",
                        "within_10",
                        "within_15",
                        "rmse",
                        "correlation",
                    ),
                )
            ),
            thresholds=tuple(dict(threshold) for threshold in accuracy_data.get("thresholds", [])),
            inclusive=bool(accuracy_data.get("inclusive", False)),
            marks=marks,
        )
        return CheckRule(
            version=str(data.get("version", "1.0")),
            description=str(data.get("description", "")),
            chip=data.get("chip"),
            values=values,
            accuracy=accuracy,
            issue_priority=normalize_check_issue_priority(data.get("issue_priority")),
        )
