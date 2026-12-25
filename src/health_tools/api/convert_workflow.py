"""转换规则草拟、确认和试转。"""

import csv
import hashlib
import json
from dataclasses import fields
from pathlib import Path

import pandas as pd
import yaml

from health_tools.api.errors import RequestValidationError
from health_tools.api.models import BatchResult, ConvertRequest
from health_tools.core.converter import DataConverter
from health_tools.core.offline_input_filter import file_hash
from health_tools.models.rules import ChipRule, ConvertRule
from health_tools.rules.loader import RuleLoader


def _read(source, config):
    header = config.get("header_row", 1)
    start = config.get("data_start_row", header + 1)
    delimiter = config.get("delimiter", ",")
    if header < 1 or start <= header:
        raise ValueError("表头或数据行设置无效")
    with source.open(encoding=config.get("encoding", "utf-8-sig"), newline="") as stream:
        for _ in range(header - 1):
            next(stream, None)
        reader = csv.reader(stream, delimiter=delimiter, strict=True)
        names = next(reader, [])
        if not names or any(not name.strip() for name in names) or len(set(names)) != len(names):
            raise ValueError("表头为空或列名重复")
        for _ in range(start - header - 1):
            next(reader, None)
        for number, row in enumerate(reader, start):
            if len(row) != len(names):
                raise ValueError(f"第{number}行字段数错误")
    frame = pd.read_csv(
        source,
        encoding=config.get("encoding", "utf-8-sig"),
        sep=delimiter,
        skiprows=[i for i in range(start - 1) if i != header - 1],
    )
    if frame.empty:
        raise ValueError("没有数据行")
    return frame


def check_rule(source: Path, rule: ConvertRule, chip: ChipRule) -> dict:
    if rule.target_chip and rule.target_chip != chip.chip:
        raise ValueError(f"芯片冲突: {rule.target_chip} / {chip.chip}")
    frame = _read(source, rule.csv)
    if rule.column_mapping and (rule.source_columns or rule.target_columns):
        raise ValueError("映射和源目标列列表冲突")
    if len(rule.source_columns) != len(rule.target_columns):
        raise ValueError("源目标列数量不一致")
    mapping = rule.column_mapping or dict(zip(rule.source_columns, rule.target_columns))
    if len(mapping) != len(set(mapping.values())) or len(set(rule.source_columns)) != len(
        rule.source_columns
    ):
        raise ValueError("重复映射")
    targets = set(mapping.values()) | set(rule.computed)
    if not targets or set(mapping.values()) & set(rule.computed) or targets - set(chip.columns):
        raise ValueError(f"映射为空、重复或存在未知目标: {sorted(targets - set(chip.columns))}")
    if set(rule.forward_fill) - targets or set(rule.expand_repeat) - targets:
        raise ValueError("填充或展开列未映射")
    if rule.forward_fill and not rule.split:
        raise ValueError("forward_fill 需要明确的分段规则")
    converter = DataConverter(rule, chip.columns)
    if rule.extra_source:
        for config in converter._extra_source_configs():
            extra = converter._resolve_extra_source_file(source, config)
            if not extra:
                raise ValueError("缺少额外数据源")
            align = config.get("align", {})
            other = converter._read_extra_source_csv(extra, config)
            left = converter._normalize_align_key(
                frame[align["left_on"]], align.get("left_extract")
            )
            right = converter._normalize_align_key(
                other[align["right_on"]], align.get("right_extract")
            )
            if right.duplicated().any() or left.isna().any() or not left.isin(right).all():
                raise ValueError(f"额外数据对齐失败: {extra}")
            if not config.get("column_mapping") or set(config["column_mapping"]) - set(other):
                raise ValueError("额外数据列缺失")
        frame = converter._merge_extra_source(frame, source)
        if converter.extra_source_align_errors:
            raise ValueError("额外数据对齐失败")
    missing = set(mapping) - set(frame)
    if missing:
        raise ValueError(f"未知源列: {sorted(missing)}")
    if any(frame[col].isna().all() for col in mapping):
        raise ValueError("映射列无数据")
    if rule.split:
        modes = [key for key in ("by_size", "by_column", "by_time") if rule.split.get(key)]
        if len(modes) != 1 or (modes[0] == "by_time" and not rule.split.get("time_column")):
            raise ValueError("分段配置无效")
    segments = converter._split_frames(frame)
    if not segments or sum(map(len, segments)) != len(frame):
        raise ValueError("分段丢失数据")
    outputs = []
    row_map = []
    offset = 0
    for number, segment in enumerate(segments, 1):
        frame_col = next((col for col, target in mapping.items() if target == "FRAME_ID"), None)
        if rule.forward_fill and frame_col:
            diff = pd.to_numeric(segment[frame_col], errors="raise").diff().iloc[1:]
            if not diff.eq(1).all():
                raise ValueError("forward_fill 不能跨帧号断点")
        row_map.append(
            dict(
                segment=number,
                source_first=offset + 1,
                target_first=offset + 1,
                rows=len(segment),
                expand_repeat=rule.expand_repeat,
            )
        )
        offset += len(segment)
        result = converter._convert_segment(segment)
        if result.empty or result.isna().any().any():
            raise ValueError("试转无数据或分段内存在未填充值")
        for target in targets:
            values = pd.to_numeric(result[target], errors="raise")
            if not values.between(-(2**31), 2**31 - 1).all() or (values % 1 != 0).any():
                raise ValueError(f"{target} 不是 int32")
        outputs.append(result)
    converted = pd.concat(outputs, ignore_index=True)
    return {
        "source": str(source),
        "sha256": file_hash(source),
        "rows": len(converted),
        "row_mapping": row_map,
        "segments": [len(part) for part in outputs],
        "zero_filled": sorted(set(chip.columns) - targets),
        "sample": json.loads(converted.head(5).to_json(orient="records")),
        "converted_sha256": hashlib.sha256(converted.to_csv(index=False).encode()).hexdigest(),
    }


def workflow(request: ConvertRequest) -> BatchResult:
    source, output = request.input_path, request.output_path
    if not source or not source.is_file() or not output or not request.chip_name:
        raise RequestValidationError("工作流需要单个 CSV、输出文件和目标芯片")
    if output.exists():
        raise RequestValidationError("输出文件已存在")
    try:
        chip = RuleLoader.load_chip_rule(request.chip_name)
        stage = request.workflow
        if stage in ("scan", "draft"):
            with source.open(encoding="utf-8-sig") as stream:
                first = stream.readline()
            header = 2 if first.startswith("Version") or "," not in first else 1
            config = {"header_row": header, "data_start_row": header + 1, "delimiter": ","}
            frame = _read(source, config)
            payload = {
                "sha256": file_hash(source),
                "target_chip": chip.chip,
                "csv": config,
                "columns": list(frame),
                "targets": chip.columns,
                "rows": len(frame),
            }
            if stage == "draft":
                payload["column_mapping"] = {name: name for name in frame if name in chip.columns}
                payload["confirmed"] = False
            content = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)
        else:
            if not request.rule_file:
                raise ValueError("需要指定 -r 回答或规则文件")
            path = Path(request.rule_file)
            data = yaml.safe_load(path.read_text(encoding="utf8"))
            if not isinstance(data, dict) or data.get("target_chip") != chip.chip:
                raise ValueError("规则芯片冲突或格式错误")
            if stage == "answers":
                if data.pop("confirmed", False) is not True or data.pop(
                    "sha256", None
                ) != file_hash(source):
                    raise ValueError("需要确认映射及原始文件哈希")
                for key in ("columns", "targets", "rows"):
                    data.pop(key, None)
            elif stage != "check":
                raise ValueError("未知工作流阶段")
            unknown = set(data) - {field.name for field in fields(ConvertRule)} - {"version"}
            if unknown:
                raise ValueError(f"未知规则字段: {sorted(unknown)}")
            data.pop("version", None)
            rule = ConvertRule(**data)
            report = check_rule(source, rule, chip)
            if stage == "answers":
                content = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
            else:
                report["rule_sha256"] = file_hash(path)
                content = json.dumps(report, ensure_ascii=False, indent=2)
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf8") as stream:
            stream.write(content)
    except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError, csv.Error) as exc:
        raise RequestValidationError(f"转换工作流失败: {exc}") from exc
    return BatchResult("convert", artifacts=(output,))
