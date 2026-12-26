"""汇集检查证据，保持执行、质量与复审三个维度独立。"""

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import fields, is_dataclass

import numpy as np
import pandas as pd

from health_tools import __version__


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def serial(value):
    if isinstance(value, Mapping):
        return dict(value)
    if is_dataclass(value):
        return {f.name: getattr(value, f.name) for f in fields(value)}
    if isinstance(value, np.generic):
        return value.item()
    return str(value)


def metric_label(report, method):
    from health_tools.utils.accuracy import format_metric_name

    unit = {"hr": "bpm", "spo2": "百分点"}.get(report.metric, "")
    op = "≤" if report.inclusive else "<"
    for threshold in report.thresholds:
        if threshold.get("name") == method:
            if "percent" in threshold:
                return f"{method} 相对误差{op}{threshold['percent']}%"
            return f"{method} 绝对误差{op}{threshold['value']} {unit}"
    if method.startswith("within_"):
        return f"绝对误差{op}{method[7:]} {unit}".strip()
    if unit and method in ("mae", "rmse"):
        return f"{method.upper()}({unit})"
    return format_metric_name(method)


def summarize(report):
    info = report.evidence
    candidates = [event for event in report.events if "review_status" in event]
    statuses = {e["review_status"] for e in candidates}
    if not candidates and any(
        r.name == "心率金标" and r.status == "WARNING" for r in report.results
    ):
        statuses.add("pending")
    review = next(
        (s for s in ("pending", "confirmed", "dismissed") if s in statuses), "not_applicable"
    )
    pending = ["心率金标"] if review == "pending" else []
    issues = [
        r.name for r in report.results if r.name != "心率金标" and r.status in {"WARNING", "FAIL"}
    ]
    quality = report.total_status
    code = info.get("reason_code", "")
    if code in ("MISSING_COLUMN", "NO_SAMPLE_ANCHOR", "NO_VALID_PAIRS") and quality != "FAIL":
        quality = "UNKNOWN"
    return dict(
        execution_status="partial" if code else "completed",
        quality_status=quality,
        review_status=review,
        全部异常项="、".join(issues),
        待复审项="、".join(pending),
        异常项数=len(issues),
        metric=report.metric or "",
        **info,
    )


def rule_digest(rule_file):
    from health_tools.rules.loader import RuleLoader

    return digest(RuleLoader._resolve_rule_path(rule_file, "check")) if rule_file else None


def save_summary(path, request, rows, compact, reports, base, artifacts):
    policy = {
        f.name: getattr(request, f.name)
        for f in fields(request)
        if f.name
        not in {
            "input_path",
            "output_path",
            "reference_detail_output",
            "sort_output",
            "report_path",
            "workers",
            "rule_file",
            "review_path",
            "sort_report",
        }
    }
    by_path = {r.file_path.resolve(): r for r in reports}
    checks = {
        "range": "数据范围",
        "frame": "帧完整性",
        "center": "数据居中",
        "acc": "ACC异常",
        "agc": "AGC调光",
        "ipd": "Ipd转换",
    }
    enabled = set(request.checks.split(",")) if request.checks else set(checks)
    counts = Counter(row["execution_status"] for row in rows)
    files = []
    for row in rows:
        source = base / row["文件相对路径"]
        report = by_path.get(source.resolve())
        items = (
            []
            if report is None
            else [
                dict(
                    name=r.name,
                    item_status=r.status,
                    reason=r.summary,
                    threshold_ratio=r.threshold_ratio,
                    channels=r.channel_metrics,
                    details=r.details,
                )
                for r in report.results
            ]
        )
        if not report:
            items.append(
                dict(
                    name="输入",
                    item_status={"error": "ERROR", "partial": "MISSING"}.get(
                        row["execution_status"], "NOT_RUN"
                    ),
                    reason=row["reason"],
                )
            )
        if report:
            for key, name in checks.items():
                if key not in enabled:
                    items.append(dict(name=name, item_status="NOT_RUN", reason="未请求"))
                elif key == "ipd" and not report.chip.startswith("gh3036"):
                    items.append(dict(name=name, item_status="NOT_APPLICABLE", reason="芯片不适用"))
        files.append(
            dict(
                **row,
                items=items,
                events=report.events if report else [],
                reviewed_accuracy=report.reviewed_accuracy if report else None,
                accuracy=report.accuracy_result if report else None,
            )
        )
    summary = dict(
        schema_version=1,
        tool_version=__version__,
        metric=request.metric,
        rule=policy,
        rule_file_sha256=rule_digest(request.rule_file),
        rule_sha256=hashlib.sha256(
            json.dumps(policy, sort_keys=True, default=serial).encode()
        ).hexdigest(),
        column_mapping=dict(
            reference=request.ref_hr_column
            or request.ref_spo2_column
            or request.accuracy_ref_column,
            prediction=request.accuracy_online_column,
            timestamp=request.timestamp_column,
        ),
        units=dict(
            value={"hr": "bpm", "spo2": "%"}.get(request.metric),
            error={"hr": "bpm", "spo2": "百分点"}.get(request.metric),
            hit_rate="%",
        ),
        batch=dict(
            total=len(rows),
            execution={k: counts[k] for k in ("completed", "partial", "skipped", "error")},
            quality=Counter(row["quality_status"] for row in rows),
            pending=sum(row["review_status"] == "pending" for row in rows),
        ),
        files=files,
        details=compact,
        outputs=[p.name if p.parent == path.parent else str(p) for p in artifacts] + [path.name],
        report_sha256=digest(artifacts[0]) if artifacts[0].exists() else None,
    )
    path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=serial), encoding="utf8"
    )
    return {
        row["文件相对路径"]: json.dumps(row["events"], default=serial, ensure_ascii=False)
        for row in files
        if row["events"]
    }


def collect_events(report, ctx, request, positions, acc):
    """只记录检查器实际命中的区间，采样位置映射回原始数据行。"""
    from health_tools.core.checker import _spans

    frame = ctx.frame

    def value(column, index):
        if not column or column not in frame:
            return None
        v = frame[column].iat[index]
        return None if pd.isna(v) else v

    for item in report.results:
        if item.name == "ACC异常" and acc is not None:
            item.intervals = _spans(
                "XYZ", sorted(getattr(acc, "anomaly_indices", ())), "ACC_ANOMALY"
            )
        for channel, start, end, code in item.intervals:
            event = dict(
                item=item.name,
                channel=channel,
                reason_code=code,
                item_status=item.status,
                threshold=item.threshold_ratio,
                unit="%",
            )
            metrics = item.channel_metrics.get(channel, item.channel_metrics.get("-", {}))
            event.update(
                reason=item.summary,
                numerator=metrics.get("abnormal_count"),
                denominator=metrics.get("total_count"),
                measured=metrics.get("abnormal_ratio"),
            )
            if item.name == "心率金标":
                lo = int(positions[start])
                hi = int(positions[end]) if end < len(positions) else len(frame)
                event.update(
                    review_status="pending",
                    reference_start=value(
                        channel,
                        int(positions[start - 1]) if code == "REFERENCE_JUMP" and start else lo,
                    ),
                    measured=end - start if code == "REFERENCE_CONSTANT" else None,
                    reference_end=value(channel, int(positions[end - 1])),
                    duration_seconds=end - start,
                    online=value(request.accuracy_online_column or "ALGO_RESULT0", lo),
                    acc_evidence="待关联同窗证据" if ctx.acc_columns else "缺少 ACC",
                    ppg_evidence="待关联周期与峰间期" if ctx.data_columns else "缺少 PPG",
                    threshold={
                        "REFERENCE_JUMP": request.ref_step_threshold,
                        "REFERENCE_CONSTANT": request.ref_stale_seconds,
                    }.get(code),
                    unit="秒" if code == "REFERENCE_CONSTANT" else "bpm",
                )
                start, end = lo, hi
            timestamp = request.timestamp_column or "TimeStamp"
            event.update(
                start_row=start,
                end_row=end,
                frame_start=value(ctx.frame_column, start),
                frame_last=value(ctx.frame_column, end - 1),
                time_start=value(timestamp, start),
                time_last=value(timestamp, end - 1),
            )
            report.events.append(event)
    report.evidence["区间数"] = len(report.events)


def read_reviews(path):
    import csv

    from health_tools.api.errors import RequestValidationError

    reviews = {}
    if path is None:
        return reviews
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for line, row in enumerate(csv.DictReader(stream), 2):
            if not all(
                row.get(k, "").strip()
                for k in ("文件相对路径", "sha256", "事件编号", "结论", "证据", "复审人", "时间")
            ) or row["结论"] not in ("confirmed", "dismissed"):
                raise RequestValidationError(f"复审表第 {line} 行缺少证据或结论无效")
            key = (row["文件相对路径"], row["事件编号"])
            if key in reviews:
                raise RequestValidationError(f"复审事件重复: {key}")
            reviews[key] = row
    return reviews


def apply_reviews(report, relative, reviews):
    excluded = []
    for event in report.events:
        if "review_status" not in event:
            continue
        event_id = f"{event['reason_code']}-{event['start_row']}-{event['end_row']}"
        event["event_id"] = event_id
        row = reviews.get((relative, event_id))
        if row:
            event.update(review=row, review_status=row["结论"])
            if row["结论"] == "confirmed":
                excluded.append((event["start_row"], event["end_row"]))
    return excluded


def link_preflight(path, rows, metric):
    """只关联来源、指标和摘要都一致的预检测试，不依据同名文件推断。"""
    from pathlib import Path

    from health_tools.api.errors import RequestValidationError

    if not path:
        return
    if not metric:
        raise RequestValidationError("关联预检清单需要指定 --metric")
    try:
        manifest = json.loads(path.read_text("utf-8-sig"))
        if manifest["schema"] != 1:
            raise ValueError("预检清单版本不支持")
        index = {}
        for test in manifest["tests"]:
            if test["metric"] != metric or not test.get("source"):
                continue
            key = Path(test["source"]).as_posix()
            if key in index:
                raise ValueError(f"同一输入存在多个测试: {key}")
            index[key] = test
        links = {}
        for name in ("segment_diagnosis.csv", "reference_mapping.csv", "mapping_check.csv"):
            if name not in manifest["outputs"]:
                continue
            target = path.parent / name
            if digest(target) != manifest["outputs"][name]:
                raise ValueError(f"预检证据摘要变化: {name}")
            links[name] = str(target.resolve())
        for row in rows:
            key = Path(row["文件相对路径"]).as_posix()
            test = index.get(key)
            if test is None or manifest["inputs"].get(test["source"]) != row["sha256"]:
                raise ValueError(f"预检来源或输入摘要不匹配: {key}")
            row.update(
                test_id=test["test_id"],
                preflight_state=test["state"],
                mapping_passed=test.get("mapping_check", {}).get("passed"),
                **links,
            )
            actual = test.get("actual") or {}
            configured = actual.get("sample_rate")
            if (
                configured
                and row.get("detected_hz")
                and float(configured) != float(row["detected_hz"])
            ):
                row.update(
                    rate_source="时间戳冲突",
                    rate_note=f"设备配置 {configured} Hz 与时间戳不一致，暂停自动跑库",
                )
    except (ValueError, TypeError, KeyError, OSError) as exc:
        raise RequestValidationError(f"预检清单不可复用: {exc}") from exc
