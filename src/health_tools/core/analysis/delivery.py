"""从分析记录生成可追溯工作簿、产物清单及交付检查。"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from health_tools import __version__
from health_tools.core.analysis.workspace import file_digest
from health_tools.rules.loader import RuleLoader


@dataclass(frozen=True)
class AnalysisManifest:
    schema_version: int
    software: str
    rule: str
    rule_version: str
    rule_sha256: str
    requested_algorithm: str | None
    inputs: list[dict]
    outputs: dict[str, str]
    stages: dict[str, dict]


def write_manifest(output, source, records, request, workspace, paths):
    root = source.parent if source.is_file() else source
    inputs = []
    for record in records:
        file = Path(record.source)
        inputs.append(
            dict(
                test_id=record.file,
                file=str(file.relative_to(root)) if file.is_relative_to(root) else str(file),
                sha256=file_digest(file) if file.is_file() else None,
                columns={
                    k: record.features.get(k)
                    for k in ("ref_column", "pred_column", "ppg_columns", "acc_columns")
                },
                sample_rate=record.features.get("sample_rate"),
                samples=record.metrics.get("samples"),
                evaluate_samples=record.metrics.get("evaluate_samples"),
                state=record.features.get("input_status", "OK"),
                errors=record.features.get("stage_errors", {}),
                conclusion=record.conclusion,
            )
        )
    return _save_manifest(output, request, workspace, paths, inputs)


def write_hrv_manifest(output, source, summary, request, workspace, paths):
    root = source.parent if source.is_file() else source
    inputs = []
    for record in summary.records:
        names = dict.fromkeys([record.device_source, record.polar_source])
        hashes = {name: file_digest(root / name) for name in names if (root / name).is_file()}
        inputs.append(
            dict(
                test_id=record.name,
                source_hashes=hashes,
                columns=sorted({event["column"] for event in record.events}),
                samples=record.n,
                retained=record.trace.get("retained"),
                state="OK",
                conclusion=record.conclusion,
            )
        )
    for skipped in summary.skipped:
        inputs.append(
            dict(test_id=skipped["name"], state="SKIP", errors={"hrv": skipped["reason"]})
        )
    return _save_manifest(output, request, workspace, paths, inputs)


def _save_manifest(output, request, workspace, paths, inputs):
    name = request.rule_file or f"analysis_{request.analysis_type}.yaml"
    path = RuleLoader._resolve_rule_path(name, "analysis")
    version = RuleLoader._load_yaml(path).get("version", "未声明")
    manifest = AnalysisManifest(
        1,
        __version__,
        str(name),
        str(version),
        file_digest(path),
        request.offline_version,
        inputs,
        {
            str(p.relative_to(output)): file_digest(p)
            for p in paths
            if p.is_file() and p.is_relative_to(output)
        },
        {
            k: dict(status=v.status, error=v.error, fingerprint=v.fingerprint)
            for k, v in workspace.state.stages.items()
        },
    )
    path = output / "analysis_manifest.json"
    path.write_text(json.dumps(asdict(manifest), ensure_ascii=False, indent=2), "utf8")
    return path


def write_workbook(records, output, thresholds=None):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    from health_tools.core.analysis.reporting import _accuracy_rows, _check_summary, _error_unit

    book = Workbook()
    book.remove(book.active)

    def table(name, headers, rows):
        ws = book.create_sheet(name)
        ws.freeze_panes = "B2"
        ws.append(headers)
        for cell in ws[1]:
            cell.fill = PatternFill("solid", fgColor="155485")
            cell.font = Font(color="FFFFFF", bold=True)
        for index, values in enumerate(rows, 2):
            ws.append(values)
            for cell in ws[index]:
                if cell.data_type == "f":
                    cell.data_type = "s"
        ws.auto_filter.ref = ws.dimensions
        for i in range(len(headers)):
            ws.column_dimensions[get_column_letter(i + 1)].width = 38 if i in (0, 2, 3) else 19

    table(
        "逐文件",
        [
            "测试",
            "场景",
            "检查",
            "结论",
            "单位",
            "参考列",
            "算法列",
            "配对数",
            "MAE",
            "图路径",
            "警告",
            "金标质量",
            "复审状态",
            "理论频率 Hz",
            "检测频率 Hz",
            "跑库频率 Hz",
            "频率来源",
            "备注",
        ],
        (
            [
                r.file,
                r.scene,
                _check_summary(r),
                r.conclusion,
                _error_unit([r]),
                r.features.get("ref_column"),
                r.features.get("pred_column"),
                r.metrics.get("samples"),
                r.metrics.get("mae") if r.metrics.get("samples") else None,
                r.figure,
                "；".join(r.warnings),
                "暂不评价" if r.analysis_type == "spo2" else r.features.get("reference_quality"),
                r.features.get("review_status"),
                r.features.get("expected_hz"),
                r.features.get("detected_hz"),
                r.features.get("run_hz") or "未执行",
                r.features.get("rate_source"),
                r.features.get("rate_note"),
            ]
            for r in records
        ),
    )
    accuracy = _accuracy_rows(records, thresholds)
    if accuracy:
        table("准确度", list(accuracy[0]), ([r.get(k) for k in accuracy[0]] for r in accuracy))
    table(
        "窗口",
        ["测试", "开始行", "结束行（不含）", "实测状态", "姿态", "主要发现", "伴随因素", "图路径"],
        (
            [
                r.file,
                w["start_row"],
                w["end_row"],
                w["state"],
                w.get("orientation"),
                w.get("primary_cause"),
                "、".join(w.get("causes", [])[1:]),
                w.get("figure"),
            ]
            for r in records
            for w in r.features.get("signal_windows", [])
        ),
    )
    book.save(output)
    return output


def verify_report(path: Path):
    """重新打开文档，校验必需结构。"""
    if path.suffix == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True)
        try:
            if not book.sheetnames or not book.active.max_row:
                raise ValueError("工作簿缺少数据")
        finally:
            book.close()
    elif path.suffix == ".pptx":
        from pptx import Presentation

        slides = Presentation(str(path)).slides
        if not slides or any(not slide.shapes for slide in slides):
            raise ValueError("演示文稿缺少页面或包含空页")
    elif not path.read_text("utf8").strip():
        raise ValueError("报告为空")
