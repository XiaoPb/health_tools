"""检查证据与跨格式复用的合成验收。"""

import csv
import json

import pytest
from click.testing import CliRunner

from health_tools.api import CheckRequest, run_check
from health_tools.api.check_evidence import digest
from health_tools.api.check_operation import read_check_report
from health_tools.api.errors import RequestValidationError
from health_tools.commands.check import check_cmd


def sample(path, *, delta=40, online=75, ref=75):
    with path.open("w", newline="", encoding="utf8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Version: GH3036"])
        writer.writerow(
            [
                "TimeStamp",
                "FRAME_ID",
                "ALGO_RESULT0",
                "REF_RESULT0",
                "ALGO_RESULT5",
                "REF_RESULT5",
                "ACCX",
                "ACCY",
                "ACCZ",
                "Rawdata0",
                "Rawdata1",
            ]
        )
        for index in range(250):
            writer.writerow(
                [
                    delta * index,
                    index + (5 if index >= 100 else 0),
                    online,
                    ref,
                    96,
                    98,
                    0,
                    0,
                    0,
                    1,
                    2,
                ]
            )
    return path


@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
@pytest.mark.parametrize("inclusive,expected", [(False, 0), (True, 100)])
def test_spo2_custom_report(tmp_path, suffix, inclusive, expected):
    source = sample(tmp_path / "test.csv", online=0, delta=20)
    before = digest(source)
    result = run_check(
        CheckRequest(
            input_path=source,
            chip_name="gh3036",
            metric="spo2",
            timestamp_column="TimeStamp",
            timestamp_base_ms=40,
            checks="frame,ref",
            ref_spo2_column="REF_RESULT5",
            accuracy_enabled=True,
            accuracy_inclusive=inclusive,
            accuracy_methods=("mae", "within_2"),
            output_path=tmp_path / f"custom.{suffix}",
        )
    )
    summary = json.loads(result.summary_path.read_text("utf8"))
    row = summary["files"][0]
    assert row["血氧金标(结果)"] == "NOT_APPLICABLE"
    assert row["detected_hz"] == 50 and row["run_hz"] is None
    assert row["accuracy"]["online"]["samples"] == 250
    assert row["accuracy"]["online"]["within_2"] == expected
    assert "BPM" not in str(row).upper()
    assert any(("≤" if inclusive else "<") + "2 百分点" in key for key in row)
    assert read_check_report(result.report_path) == read_check_report(result.summary_path)
    assert digest(source) == before
    assert row["quality_status"] == "FAIL"
    assert any(event["start_row"] == 100 for event in row["events"])


@pytest.mark.parametrize("online", [0, 75])
def test_hr_anchor_and_review(tmp_path, online):
    source = sample(tmp_path / "hr.csv", online=online)
    result = run_check(
        CheckRequest(
            input_path=source,
            chip_name="gh3036",
            metric="hr",
            checks="ref",
            ref_hr_column="REF_RESULT0",
            accuracy_enabled=True,
        )
    )
    row = json.loads(result.summary_path.read_text("utf8"))["files"][0]
    assert row["reference_count"] == 250
    if online:
        assert row["review_status"] == "pending"
        assert row["accuracy"]["online"]["samples"] == 250
        assert row["events"][0]["end_row"] == 250
    else:
        assert row["reason_code"] == "NO_SAMPLE_ANCHOR"
        assert row["Online准确度样本数"] == 0
        assert row["Online MAE(bpm)"] == ""
    assert row["quality_status"] == "UNKNOWN"
    assert "金标列没有有效数值" not in str(row)


def test_no_accuracy_and_stale_report(tmp_path):
    source = sample(tmp_path / "single.csv")
    result = run_check(
        CheckRequest(input_path=source, chip_name="gh3036", checks="frame,acc,center")
    )
    row = result.rows[0]
    assert not any("准确度" in key for key in row)
    assert row["异常项数"] >= 3
    assert row["区间数"] >= 4
    source.write_text("changed", encoding="utf8")
    with pytest.raises(RequestValidationError, match="SHA-256"):
        run_check(
            CheckRequest(
                sort_report=True, report_path=result.summary_path, sort_output=tmp_path / "sort"
            )
        )
    result.report_path.write_text("changed", encoding="utf8")
    with pytest.raises(RequestValidationError, match="SHA-256"):
        read_check_report(result.report_path)


def test_rule_conflict(tmp_path):
    rule = tmp_path / "check.yaml"
    rule.write_text("version: 1.0\nmetric: spo2\n", encoding="utf8")
    result = CliRunner().invoke(check_cmd, ["-i", str(tmp_path), "--metric", "hr", "-r", str(rule)])
    assert (
        result.exit_code != 0 and "--metric=hr" in result.output and "metric=spo2" in result.output
    )


@pytest.mark.parametrize("decision,remaining", [("dismissed", 250), ("confirmed", 0)])
def test_manual_review_preserves_original(tmp_path, decision, remaining):
    from dataclasses import replace

    source = sample(tmp_path / "hr.csv")
    request = CheckRequest(
        input_path=source,
        chip_name="gh3036",
        metric="hr",
        checks="ref",
        ref_hr_column="REF_RESULT0",
        accuracy_enabled=True,
    )
    result = run_check(request)
    item = json.loads(result.summary_path.read_text("utf8"))["files"][0]
    review = tmp_path / "review.csv"
    with review.open("w", encoding="utf8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["文件相对路径", "sha256", "事件编号", "结论", "证据", "复审人", "时间"])
        writer.writerow(
            [
                source.name,
                digest(source),
                item["events"][0]["event_id"],
                decision,
                "同窗对照",
                "复审员",
                "2026-12-26",
            ]
        )
    checked = run_check(replace(request, review_path=review, output_path=tmp_path / "reviewed.csv"))
    file = json.loads(checked.summary_path.read_text("utf8"))["files"][0]
    assert file["review_status"] == decision
    assert file["accuracy"]["online"]["samples"] == 250
    assert file["reviewed_accuracy"]["online"]["samples"] == remaining


def test_legacy_reference_and_compact_only(tmp_path):
    path = tmp_path / "legacy.csv"
    path.write_text(
        "文件名,总异常(结果),血氧金标(结果),帧完整性(结果)\na.csv,FAIL,FAIL,PASS\nb.csv,FAIL,FAIL,FAIL\n",
        encoding="utf8",
    )
    rows = read_check_report(path, "spo2")[1]
    assert [row["总异常(结果)"] for row in rows] == ["PASS", "FAIL"]
    assert rows[0]["历史血氧金标"] == "FAIL"
    path.write_text("文件名,检查项,状态\na.csv,帧完整性,FAIL\n", encoding="utf8")
    _, rows, details = read_check_report(path)
    assert not rows and details[0]["状态"] == "FAIL"


def test_mixed_rates_are_isolated(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from health_tools.api.analysis_operation import _escalate
    from health_tools.api.models import AnalyzeRequest
    from health_tools.core.analysis.models import AnalysisRecord

    records = []
    for hz in (25, 50, 25.4):
        source = sample(tmp_path / f"{hz}.csv")
        records.append(
            AnalysisRecord(
                file=source.name,
                source=str(source),
                analysis_type="hr",
                conclusion="证据不足",
                features={"detected_hz": hz},
            )
        )
    calls = []

    def fake(request, context):
        calls.append((request.hba_fs, [p.name for p in request.input_path.glob("*.csv")]))
        return SimpleNamespace(output_dir=request.output_path, logs=[])

    monkeypatch.setattr("health_tools.api.offline_operation.run_offline", fake)
    monkeypatch.setattr(
        "health_tools.api.analysis_operation.analyze_psd_directory", lambda *args: {}
    )
    _escalate(
        AnalyzeRequest(tmp_path, tmp_path / "out"),
        records,
        tmp_path,
        "gh3036",
        SimpleNamespace(offline={"enabled": True}),
        tmp_path / "out",
        None,
    )
    assert calls == [(25, ["25.csv"]), (50, ["50.csv"])]
    assert records[-1].warnings and not any(r.features.get("run_hz") for r in records)


def test_preflight_requires_matching_input_and_outputs(tmp_path):
    source = sample(tmp_path / "raw.csv")
    manifest = tmp_path / "manifest.json"
    table = tmp_path / "reference_mapping.csv"
    table.write_text("test_id,metric\nT1,hr\n", encoding="utf8")
    manifest.write_text(
        json.dumps(
            dict(
                schema=1,
                inputs={source.name: digest(source)},
                outputs={table.name: digest(table)},
                tests=[
                    dict(
                        test_id="T1",
                        source=source.name,
                        state="completed",
                        metric="hr",
                        actual={"sample_rate": 50},
                    )
                ],
            )
        ),
        encoding="utf8",
    )
    request = CheckRequest(
        input_path=source,
        chip_name="gh3036",
        metric="hr",
        checks="frame",
        preflight_manifest=manifest,
    )
    row = read_check_report(run_check(request).summary_path)[1][0]
    assert row["test_id"] == "T1" and row[table.name] == str(table.resolve())
    assert row["rate_source"] == "时间戳冲突"
    table.write_text("changed", encoding="utf8")
    with pytest.raises(RequestValidationError, match="预检证据摘要变化"):
        run_check(request)


def test_missing_reference_does_not_hide_quality_failure(tmp_path):
    source = sample(tmp_path / "raw.csv")
    result = run_check(
        CheckRequest(
            input_path=source,
            chip_name="gh3036",
            metric="spo2",
            checks="frame,ref",
            ref_spo2_column="missing",
            accuracy_enabled=True,
        )
    )
    row = result.rows[0]
    assert row["execution_status"] == "partial"
    assert row["quality_status"] == "FAIL"
    assert row["Online准确度样本数"] == 0
    assert row["reason_code"] == "MISSING_COLUMN"


def test_local_loss_and_rate_change_are_distinct():
    import pandas as pd

    from health_tools.core.check_sampling import rate_evidence

    frame = pd.DataFrame({"FRAME_ID": range(301)})
    delta = pd.Series([40.0] * 300, index=range(1, 301))
    delta.loc[22] = 80
    assert rate_evidence(frame, delta, "FRAME_ID")["detected_hz"] == 25
    delta.loc[281:] = 20
    evidence = rate_evidence(frame, delta, "FRAME_ID")
    assert evidence["detected_hz"] is None
    assert evidence["rate_change_rows"] == [(281, 301)]
    delta.iloc[::2] = 0
    assert rate_evidence(frame, delta, "FRAME_ID")["rate_source"] == "时间戳冲突"
