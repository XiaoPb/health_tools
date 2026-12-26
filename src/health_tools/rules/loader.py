import math
import re
from dataclasses import replace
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
    HrvAlignmentRule,
    HrvArtifactsRule,
    HrvCriterionRule,
    HrvInputsRule,
    HrvReportsRule,
    HrvRule,
    HrvSourceRule,
    ParsePattern,
    ParseRule,
    normalize_check_issue_priority,
)
from health_tools.utils.columns import expand_columns as _expand_columns


def _as_mapping(value: Any, path: str) -> Dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{path} 必须是映射")
    return value


def _optional_str(value: Any, path: str, *, default: Optional[str] = None) -> Optional[str]:
    if value is None:
        return default
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path} 必须是非空字符串")
    return value.strip()


def _required_str(value: Any, path: str) -> str:
    result = _optional_str(value, path)
    if result is None:
        raise ValueError(f"{path} 不能为空")
    return result


def _str_list(value: Any, path: str) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise ValueError(f"{path} 必须是字符串列表")
    return [item.strip() for item in value]


def _optional_float(
    value: Any,
    path: str,
    *,
    default: Optional[float] = None,
    positive: bool = False,
    minimum: Optional[float] = None,
) -> Optional[float]:
    if value is None:
        return default
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
    ):
        raise ValueError(f"{path} 必须是有限数值")
    number = float(value)
    if positive and number <= 0:
        raise ValueError(f"{path} 必须大于 0")
    if minimum is not None and number < minimum:
        raise ValueError(f"{path} 不能小于 {minimum}")
    return number


def _optional_int(
    value: Any,
    path: str,
    *,
    default: Optional[int] = None,
    minimum: int = 0,
) -> Optional[int]:
    if value is None:
        return default
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise ValueError(f"{path} 必须是不小于 {minimum} 的整数")
    return value


def _optional_bool(value: Any, path: str, *, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"{path} 必须是布尔值")
    return value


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
            rri=data.get("rri", {}),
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
    def _build_inline_parse(cls, value: Any, path: str) -> Optional[ParseRule]:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError(f"{path} 必须是映射")
        regex = _required_str(value.get("regex"), f"{path}.regex")
        columns = _str_list(value.get("columns"), f"{path}.columns")
        if not columns:
            raise ValueError(f"{path}.columns 必须是非空列表")
        separator = _optional_str(value.get("separator"), f"{path}.separator") or ","
        try:
            return ParseRule(regex=regex, columns=columns, separator=separator)
        except re.error as exc:
            raise ValueError(f"{path}.regex 正则错误: {exc}") from exc

    @classmethod
    def _build_hrv_source(cls, data: Dict[str, Any], path: str) -> HrvSourceRule:
        source_format = _optional_str(data.get("format"), f"{path}.format") or "csv"
        path_regex = _required_str(data.get("path_regex"), f"{path}.path_regex")
        try:
            source = HrvSourceRule(
                format=source_format,
                path_regex=path_regex,
                chip=_optional_str(data.get("chip"), f"{path}.chip"),
                rri_name=_optional_str(data.get("rri_name"), f"{path}.rri_name"),
                rri_columns=_str_list(data.get("rri_columns"), f"{path}.rri_columns"),
                valid_column=_optional_str(data.get("valid_column"), f"{path}.valid_column"),
                frame_column=_optional_str(data.get("frame_column"), f"{path}.frame_column"),
                sample_rate=_optional_float(
                    data.get("sample_rate"), f"{path}.sample_rate", positive=True
                ),
                phase=_optional_int(data.get("phase"), f"{path}.phase", minimum=0),
                parse_rule=_optional_str(data.get("parse_rule"), f"{path}.parse_rule"),
                parse=cls._build_inline_parse(data.get("parse"), f"{path}.parse"),
                regex=_optional_str(data.get("regex"), f"{path}.regex"),
                columns=_str_list(data.get("columns"), f"{path}.columns"),
                rri_column=_optional_str(data.get("rri_column"), f"{path}.rri_column"),
                contact_column=_optional_str(data.get("contact_column"), f"{path}.contact_column"),
                contact_values=_str_list(data.get("contact_values"), f"{path}.contact_values"),
                interval_unit=data.get("interval_unit", "ms"),
                timestamp_column=_optional_str(
                    data.get("timestamp_column"), f"{path}.timestamp_column"
                ),
                timestamp_unit=data.get("timestamp_unit", "ms"),
                rr_min_ms=cast(
                    float,
                    _optional_float(
                        data.get("rr_min_ms"), f"{path}.rr_min_ms", default=300.0, positive=True
                    ),
                ),
                rr_max_ms=cast(
                    float,
                    _optional_float(
                        data.get("rr_max_ms"), f"{path}.rr_max_ms", default=2000.0, positive=True
                    ),
                ),
                delimiter=_optional_str(data.get("delimiter"), f"{path}.delimiter"),
                encoding=_optional_str(data.get("encoding"), f"{path}.encoding"),
                header_row=_optional_int(data.get("header_row"), f"{path}.header_row", minimum=1),
                data_start_row=_optional_int(
                    data.get("data_start_row"), f"{path}.data_start_row", minimum=1
                ),
            )
        except re.error as exc:
            raise ValueError(f"{path}.path_regex 正则错误: {exc}") from exc
        if source.format not in {"csv", "chip", "log"}:
            raise ValueError(f"{path}.format 仅支持 csv、chip 或 log")
        if source.format != "log" and (
            source.parse is not None or source.parse_rule or source.regex
        ):
            raise ValueError(f"{path} 仅 log 格式支持 parse、parse_rule 或 regex")
        if source.format == "chip":
            if not source.chip:
                raise ValueError(f"{path}.chip 是 chip 格式的必填项")
        elif source.format == "csv":
            if not source.rri_name and not source.rri_columns:
                raise ValueError(f"{path} 必须提供 rri_name 或 rri_columns")
            if source.phase is not None and source.sample_rate is None:
                raise ValueError(f"{path}.phase 需要同时配置 sample_rate")
        else:
            parse_modes = sum(
                [
                    source.parse is not None,
                    bool(source.parse_rule),
                    bool(source.regex),
                ]
            )
            if parse_modes != 1:
                raise ValueError(
                    f"{path} 的 log 格式必须且只能提供 parse、parse_rule 或 regex+columns 之一"
                )
            if source.parse is None and not source.parse_rule and not source.columns:
                raise ValueError(f"{path}.columns 是 regex 格式的必填项")
            if not source.rri_column:
                raise ValueError(f"{path}.rri_column 是 log 格式的必填项")
        if source.rr_min_ms >= source.rr_max_ms:
            raise ValueError(f"{path}.rr_min_ms 必须小于 rr_max_ms")
        return source

    @classmethod
    def _build_hrv_sources(cls, value: Any, path: str) -> List[HrvSourceRule]:
        if isinstance(value, dict):
            items = [value]
        elif isinstance(value, list) and value:
            items = value
        else:
            raise ValueError(f"{path} 必须是映射或非空列表")
        sources: List[HrvSourceRule] = []
        for index, item in enumerate(items):
            sources.append(
                cls._build_hrv_source(_as_mapping(item, f"{path}[{index}]"), f"{path}[{index}]")
            )
        return sources

    @classmethod
    def _build_hrv_inputs(cls, data: Dict[str, Any]) -> HrvInputsRule:
        mode = _optional_str(data.get("mode"), "inputs.mode") or "prealigned"
        if mode not in {"prealigned", "separate"}:
            raise ValueError("inputs.mode 必须是 prealigned 或 separate")
        if mode == "prealigned":
            path_regex = _required_str(data.get("path_regex"), "inputs.path_regex")
            name_group = _optional_str(data.get("name_group"), "inputs.name_group") or "name"
            if name_group not in re.compile(path_regex).groupindex:
                raise ValueError(f"inputs.path_regex 缺少命名捕获组 '{name_group}'")
            return HrvInputsRule(
                mode=mode,
                path_regex=path_regex,
                name_group=name_group,
                category_group=_optional_str(data.get("category_group"), "inputs.category_group"),
                device_unit=data.get("device_unit", "ms"),
                polar_unit=data.get("polar_unit", "ms"),
                device_timestamp=_optional_str(
                    data.get("device_timestamp"), "inputs.device_timestamp"
                ),
                polar_timestamp=_optional_str(
                    data.get("polar_timestamp"), "inputs.polar_timestamp"
                ),
                timestamp_unit=data.get("timestamp_unit", "ms"),
                device_column=_optional_str(
                    data.get("device_column"), "inputs.device_column", default="device"
                )
                or "device",
                polar_column=_optional_str(
                    data.get("polar_column"), "inputs.polar_column", default="polar_raw"
                )
                or "polar_raw",
                polar_base_column=_optional_str(
                    data.get("polar_base_column"), "inputs.polar_base_column", default="polar_base"
                )
                or "polar_base",
                use_polar_base=_optional_bool(
                    data.get("use_polar_base"), "inputs.use_polar_base", default=False
                ),
            )
        pair_key = _optional_str(data.get("pair_key"), "inputs.pair_key") or "name"
        device = cls._build_hrv_sources(data.get("device"), "inputs.device")
        polar = cls._build_hrv_sources(data.get("polar"), "inputs.polar")
        for side, sources in (("device", device), ("polar", polar)):
            for index, source in enumerate(sources):
                if pair_key not in re.compile(source.path_regex).groupindex:
                    raise ValueError(
                        f"inputs.{side}[{index}].path_regex 缺少配对捕获组 '{pair_key}'"
                    )
        return HrvInputsRule(
            mode=mode,
            pair_key=pair_key,
            category_group=_optional_str(data.get("category_group"), "inputs.category_group"),
            device=device,
            polar=polar,
        )

    @classmethod
    def _build_hrv_rule(cls, data: Dict[str, Any]) -> HrvRule:
        inputs = cls._build_hrv_inputs(_as_mapping(data.get("inputs"), "inputs"))
        raw_criteria = data.get("criteria")
        if not isinstance(raw_criteria, list) or not raw_criteria:
            raise ValueError("HRV 规则 'criteria' 必须是非空列表")
        criteria: List[HrvCriterionRule] = []
        labels: Set[str] = set()
        for index, item in enumerate(raw_criteria):
            if not isinstance(item, dict):
                raise ValueError(f"criteria[{index}] 必须是映射")
            try:
                criterion = HrvCriterionRule(
                    metric=str(item.get("metric", "")),
                    op=str(item.get("op", "")),
                    threshold=float(item["threshold"]),
                    pass_ratio=float(item.get("pass_ratio", 1.0)),
                    label=str(item.get("label") or ""),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"criteria[{index}] 无效: {exc}") from exc
            if criterion.label in labels:
                suffix = 2
                while f"{criterion.label}#{suffix}" in labels:
                    suffix += 1
                criterion = replace(criterion, label=f"{criterion.label}#{suffix}")
            labels.add(criterion.label)
            criteria.append(criterion)
        alignment_data = _as_mapping(data.get("alignment"), "alignment")
        artifacts_data = _as_mapping(data.get("artifacts"), "artifacts")
        reports_data = _as_mapping(data.get("reports"), "reports")
        return HrvRule(
            inputs=inputs,
            criteria=criteria,
            alignment=HrvAlignmentRule(
                segment_beats=cast(
                    int,
                    _optional_int(
                        alignment_data.get("segment_beats"),
                        "alignment.segment_beats",
                        default=50,
                        minimum=1,
                    ),
                ),
                continuity_penalty=cast(
                    float,
                    _optional_float(
                        alignment_data.get("continuity_penalty"),
                        "alignment.continuity_penalty",
                        default=4.0,
                        minimum=0,
                    ),
                ),
                clean=_optional_bool(alignment_data.get("clean"), "alignment.clean", default=True),
                trim=_optional_bool(alignment_data.get("trim"), "alignment.trim", default=True),
                mae_bad_ms=cast(
                    float,
                    _optional_float(
                        alignment_data.get("mae_bad_ms"),
                        "alignment.mae_bad_ms",
                        default=22.0,
                        minimum=0,
                    ),
                ),
                lag_range=cast(
                    int,
                    _optional_int(
                        alignment_data.get("lag_range"),
                        "alignment.lag_range",
                        default=150,
                        minimum=1,
                    ),
                ),
            ),
            artifacts=HrvArtifactsRule(
                enabled=_optional_bool(
                    artifacts_data.get("enabled"), "artifacts.enabled", default=True
                ),
                residual_ms=cast(
                    float,
                    _optional_float(
                        artifacts_data.get("residual_ms"),
                        "artifacts.residual_ms",
                        default=40.0,
                        minimum=0,
                    ),
                ),
                use_residual=_optional_bool(
                    artifacts_data.get("use_residual"), "artifacts.use_residual", default=True
                ),
                use_missed=_optional_bool(
                    artifacts_data.get("use_missed"), "artifacts.use_missed", default=True
                ),
                use_extra=_optional_bool(
                    artifacts_data.get("use_extra"), "artifacts.use_extra", default=True
                ),
                use_ectopic=_optional_bool(
                    artifacts_data.get("use_ectopic"), "artifacts.use_ectopic", default=True
                ),
            ),
            reports=HrvReportsRule(
                xlsx=_optional_bool(reports_data.get("xlsx"), "reports.xlsx", default=True),
                ppt=_optional_bool(reports_data.get("ppt"), "reports.ppt", default=True),
                charts=_optional_bool(reports_data.get("charts"), "reports.charts", default=True),
            ),
            description=str(data.get("description", "")),
        )

    @classmethod
    def load_analysis_rule(cls, rule_file: str) -> AnalysisRule:
        rule_path = cls._resolve_rule_path(rule_file, "analysis")
        data = cls._load_yaml(rule_path)
        hrv = cls._build_hrv_rule(data) if data.get("type") == "hrv" else None
        return AnalysisRule(
            type=data.get("type", "hr"),
            columns=data.get("columns", {}),
            detectors=data.get("detectors", []),
            thresholds=data.get("thresholds", {}),
            causes=data.get("causes", []),
            sampling=data.get("sampling", {}),
            offline=data.get("offline", {}),
            description=data.get("description", ""),
            hrv=hrv,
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
        group = "5" if data.get("metric") == "spo2" else "0"
        marks = tuple(_build_accuracy_mark(mark) for mark in accuracy_data.get("marks", []))
        accuracy = CheckAccuracyRule(
            enabled=bool(accuracy_data.get("enabled", False)),
            ref_column=str(accuracy_data.get("ref_column", "REF_RESULT" + group)),
            online_column=str(accuracy_data.get("online_column", "ALGO_RESULT" + group)),
            comp_column=accuracy_data.get("comp_column", "COMP_RESULT" + group),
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
