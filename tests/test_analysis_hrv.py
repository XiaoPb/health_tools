"""HRV 分析命令的端到端测试。"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner

from health_tools.api import AnalyzeRequest, RequestValidationError, run_analyze
from health_tools.cli import main


def _rr(count: int = 200, seed: int = 11) -> np.ndarray:
    rng = np.random.default_rng(seed)
    index = np.arange(count)
    return 800 + 30 * np.sin(index / 10.0) + rng.normal(0, 3, count)


def _write_prealigned(path: Path, name: str, values: np.ndarray) -> None:
    path.mkdir(parents=True, exist_ok=True)
    with (path / f"{name}_prealigned.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["device", "polar_raw"])
        for value in values:
            writer.writerow([f"{value:.3f}", f"{value + 0.5:.3f}"])


def test_analyze_hrv_prealigned_generates_reports(tmp_path: Path):
    values = _rr()
    data = tmp_path / "data"
    _write_prealigned(data, "坐_1", values)
    _write_prealigned(data, "躺_1", values + 2)

    result = run_analyze(AnalyzeRequest(data, tmp_path / "out", analysis_type="hrv", report="all"))

    output = tmp_path / "out"
    assert (output / "analysis_report.pptx").exists()
    assert (output / "analysis_report.md").exists()
    assert (output / "hrv_result.xlsx").exists()
    assert (output / "hrv_summary.csv").exists()
    assert (output / "hrv_summary.json").exists()
    assert (output / "figures" / "hrv" / "aggregate" / "aggregate_by_file.png").exists()
    assert (output / "analysis_state.json").exists()
    assert {path.suffix for path in result.reports} == {".pptx", ".md", ".xlsx"}
    assert result.conclusion_counts == {"达标": 2}
    assert all(item.status.value == "OK" for item in result.batch.items)

    summary = json.loads((output / "hrv_summary.json").read_text(encoding="utf-8"))
    assert summary["overall_pass"] is True
    assert [record["name"] for record in summary["records"]] == ["坐_1", "躺_1"]
    assert all(record["overall_pass"] for record in summary["records"])


def test_analyze_hrv_separate_rule_with_path_regex(tmp_path: Path):
    values = _rr()
    data = tmp_path / "data"
    (data / "device" / "坐_1").mkdir(parents=True)
    with (data / "device" / "坐_1" / "device.csv").open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(["RRI"])
        writer.writerows([[f"{value:.3f}"] for value in values])
    (data / "polar").mkdir()
    (data / "polar" / "坐_1.log").write_text(
        "".join(f"RR: {value:.3f}\n" for value in values), encoding="utf-8"
    )
    rule = tmp_path / "hrv.yaml"
    rule.write_text(
        """
version: "1.0"
type: hrv
inputs:
  mode: separate
  pair_key: pid
  device:
    path_regex: 'device/(?P<pid>[^/]+)/.*\\.csv'
    format: csv
    rri_name: RRI
  polar:
    path_regex: 'polar/(?P<pid>[^/]+)\\.log'
    format: log
    regex: 'RR: (?P<rr>[0-9.]+)'
    columns: [rr]
    rri_column: rr
alignment: {segment_beats: 50}
criteria:
  - {metric: mae, op: "<", threshold: 15, pass_ratio: 1.0}
reports: {xlsx: true, ppt: false, charts: false}
""",
        encoding="utf-8",
    )

    result = run_analyze(
        AnalyzeRequest(
            data,
            tmp_path / "out",
            analysis_type="hrv",
            rule_file=str(rule),
            report="markdown",
        )
    )

    assert (tmp_path / "out" / "hrv_result.xlsx").exists()
    assert result.conclusion_counts == {"达标": 1}
    assert not (tmp_path / "out" / "analysis_report.pptx").exists()
    assert (tmp_path / "out" / "analysis_report.md").exists()


def test_hrv_rejects_incompatible_reuse_options(tmp_path: Path):
    data = tmp_path / "data"
    _write_prealigned(data, "坐_1", _rr())

    with pytest.raises(RequestValidationError, match="HRV 分析不支持 --check-report"):
        run_analyze(
            AnalyzeRequest(
                data,
                tmp_path / "out",
                analysis_type="hrv",
                check_report_path=tmp_path / "check.csv",
            )
        )


def test_hrv_rejects_chip_and_sample_rate_cli_overrides(tmp_path: Path):
    data = tmp_path / "data"
    _write_prealigned(data, "坐_1", _rr())

    with pytest.raises(RequestValidationError, match="不使用 --chip"):
        run_analyze(AnalyzeRequest(data, tmp_path / "out", analysis_type="hrv", chip_name="gh3036"))
    with pytest.raises(RequestValidationError, match="不使用 --sample-rate"):
        run_analyze(AnalyzeRequest(data, tmp_path / "out2", analysis_type="hrv", sample_rate=25))


def test_hrv_rejects_non_hrv_rule(tmp_path: Path):
    data = tmp_path / "data"
    _write_prealigned(data, "坐_1", _rr())
    rule = tmp_path / "analysis_hr.yaml"
    rule.write_text(
        """
version: "1.0"
type: hr
columns: {}
detectors: [integrity]
thresholds: {}
causes:
  - {id: x, title: x, origin: raw, priority: 1, when: {feature: x, op: eq, value: true}}
""",
        encoding="utf-8",
    )

    with pytest.raises(RequestValidationError, match="type: hrv"):
        run_analyze(
            AnalyzeRequest(
                data,
                tmp_path / "out",
                analysis_type="hrv",
                rule_file=str(rule),
            )
        )


def test_analyze_cli_help_lists_hrv_type():
    result = CliRunner().invoke(main, ["analyze", "--help"])

    assert result.exit_code == 0
    assert "hrv" in result.output


def test_hrv_manifest_includes_skipped_and_hashes(tmp_path):
    data = tmp_path / "data"
    _write_prealigned(data, "坐_1", _rr())
    _write_prealigned(data, "坐_2", np.array([]))
    result = run_analyze(
        AnalyzeRequest(data, tmp_path / "out", analysis_type="hrv", report="markdown")
    )
    manifest = json.loads((result.output_dir / "analysis_manifest.json").read_text("utf8"))
    assert [item["state"] for item in manifest["inputs"]] == ["OK", "SKIP"]
    assert len(manifest["inputs"][0]["source_hashes"]["坐_1_prealigned.csv"]) == 64
    assert result.conclusion_counts["跳过"] == 1 and len(result.batch.items) == 2
