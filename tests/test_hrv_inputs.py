"""HRV 输入声明、路径正则与序列读取测试。"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from health_tools.core.hrv.inputs import discover_hrv_inputs, load_pair_sequences
from health_tools.models.rules import HrvInputsRule, HrvSourceRule
from health_tools.rules.loader import RuleLoader


def _write_csv(path: Path, headers, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


def _rr(count: int = 20, start: int = 800) -> list[float]:
    return [float(start + index) for index in range(count)]


def test_prealigned_path_regex_supports_name_group_and_base_column(tmp_path: Path):
    values = _rr()
    _write_csv(
        tmp_path / "坐_1_prealigned.csv",
        ["device", "polar_raw", "polar_base"],
        [[value, value + 10, value + 20] for value in values],
    )
    _write_csv(
        tmp_path / "躺_1_prealigned.csv",
        ["device", "polar_raw", "polar_base"],
        [[value, value + 10, value + 20] for value in values],
    )
    inputs = HrvInputsRule(
        mode="prealigned",
        path_regex=r"(?P<name>[^/]+)_prealigned\.csv",
        name_group="name",
        use_polar_base=True,
    )

    records = discover_hrv_inputs(tmp_path, inputs)

    assert [record.name for record in records] == ["坐_1", "躺_1"]
    assert [record.category for record in records] == ["坐", "躺"]
    device, polar, _warnings = load_pair_sequences(records[0])
    assert device.tolist() == values
    assert polar.tolist() == [value + 20 for value in values]


def test_separate_csv_and_log_sources_are_paired_by_regex_group(tmp_path: Path):
    values = _rr()
    _write_csv(tmp_path / "device" / "坐_1" / "device.csv", ["RRI"], [[v] for v in values])
    (tmp_path / "polar").mkdir()
    (tmp_path / "polar" / "坐_1.log").write_text(
        "".join(f"RR={value}\n" for value in values), encoding="utf-8"
    )
    inputs = HrvInputsRule(
        mode="separate",
        pair_key="pid",
        device=[
            HrvSourceRule(
                format="csv",
                path_regex=r"device/(?P<pid>[^/]+)/.*[.]csv",
                rri_name="RRI",
            )
        ],
        polar=[
            HrvSourceRule(
                format="log",
                path_regex=r"polar/(?P<pid>[^/]+)[.]log",
                regex=r"RR=(?P<rr>\d+)",
                columns=["rr"],
                rri_column="rr",
            )
        ],
    )

    records = discover_hrv_inputs(tmp_path, inputs)
    device, polar, warnings = load_pair_sequences(records[0])

    assert [record.name for record in records] == ["坐_1"]
    assert device.tolist() == values
    assert polar.tolist() == values
    assert warnings == []


def test_chip_source_uses_chip_model_and_sample_rate_filter(tmp_path: Path):
    values = _rr()
    rows = []
    beat = 0
    for frame in range(len(values) * 25 + 30):
        if frame % 25 == 5 and beat < len(values):
            rows.append([frame, int(values[beat]), 0, 0, 0, 1])
            beat += 1
        else:
            rows.append([frame, 0, 0, 0, 0, 0])
    _write_csv(
        tmp_path / "device" / "坐_1" / "frames.csv",
        ["frame_cnt", "rri[0]", "rri[1]", "rri[2]", "rri[3]", "rri_valid_num"],
        rows,
    )
    _write_csv(tmp_path / "polar" / "坐_1" / "polar.csv", ["RR"], [[v] for v in values])
    inputs = HrvInputsRule(
        mode="separate",
        pair_key="pid",
        device=[
            HrvSourceRule(
                format="chip",
                path_regex=r"device/(?P<pid>[^/]+)/.*[.]csv",
                chip="gh3036",
                sample_rate=25,
                frame_column="frame_cnt",
                rri_name="rri",
            )
        ],
        polar=[
            HrvSourceRule(
                format="csv",
                path_regex=r"polar/(?P<pid>[^/]+)/.*\.csv",
                rri_name="RR",
            )
        ],
    )

    record = discover_hrv_inputs(tmp_path, inputs)[0]
    device, polar, warnings = load_pair_sequences(record)

    assert device.tolist() == values
    assert polar.tolist() == values
    assert warnings == []


def test_chip_source_requires_explicit_phase_when_inference_fails(tmp_path: Path):
    rows = [[frame, 800, 0, 0, 0, 1] for frame in range(20)]
    _write_csv(
        tmp_path / "device" / "坐_1" / "frames.csv",
        ["frame_cnt", "rri[0]", "rri[1]", "rri[2]", "rri[3]", "rri_valid_num"],
        rows,
    )
    _write_csv(tmp_path / "polar" / "坐_1" / "polar.csv", ["RR"], [[v] for v in _rr()])
    inputs = HrvInputsRule(
        mode="separate",
        pair_key="pid",
        device=[
            HrvSourceRule(
                format="chip",
                path_regex=r"device/(?P<pid>[^/]+)/.*[.]csv",
                chip="gh3036",
                sample_rate=25,
                frame_column="frame_cnt",
                rri_name="rri",
            )
        ],
        polar=[
            HrvSourceRule(
                format="csv",
                path_regex=r"polar/(?P<pid>[^/]+)/.*\.csv",
                rri_name="RR",
            )
        ],
    )

    record = discover_hrv_inputs(tmp_path, inputs)[0]
    with pytest.raises(ValueError, match="无法从帧号推断"):
        load_pair_sequences(record)


def test_log_source_can_reuse_polar_parse_rule(tmp_path: Path):
    values = _rr()
    lines = ["HR, RR, MS, SC"]
    lines.extend(f"70, {value}, 1000, 1" for value in values)
    lines.append("70, 900, 2000, 0")
    lines.append("70, 100, 3000, 1")
    (tmp_path / "polar" / "坐_1").mkdir(parents=True)
    (tmp_path / "polar" / "坐_1" / "HR_1.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    _write_csv(tmp_path / "device" / "坐_1" / "device.csv", ["RRI"], [[v] for v in values])
    inputs = HrvInputsRule(
        mode="separate",
        pair_key="pid",
        device=[
            HrvSourceRule(
                format="csv",
                path_regex=r"device/(?P<pid>[^/]+)/.*[.]csv",
                rri_name="RRI",
            )
        ],
        polar=[
            HrvSourceRule(
                format="log",
                path_regex=r"polar/(?P<pid>[^/]+)/HR_[^/]+\.txt",
                parse_rule="polar_hr",
                rri_column="rr",
                contact_column="sc",
                contact_values=["1"],
            )
        ],
    )

    record = discover_hrv_inputs(tmp_path, inputs)[0]
    assert record.name == "坐_1"
    device, polar, warnings = load_pair_sequences(record)
    assert device.tolist() == values
    assert polar.tolist() == values
    assert any("RRI 范围剔除" in warning for warning in warnings)


def test_ambiguous_pair_matches_are_rejected(tmp_path: Path):
    _write_csv(tmp_path / "device" / "坐_1" / "a.csv", ["RRI"], [[800]])
    _write_csv(tmp_path / "device" / "坐_1" / "b.csv", ["RRI"], [[801]])
    _write_csv(tmp_path / "polar" / "坐_1" / "p.csv", ["RR"], [[800]])
    inputs = HrvInputsRule(
        mode="separate",
        pair_key="pid",
        device=[
            HrvSourceRule(
                format="csv", path_regex=r"device/(?P<pid>[^/]+)/.*[.]csv", rri_name="RRI"
            )
        ],
        polar=[
            HrvSourceRule(format="csv", path_regex=r"polar/(?P<pid>[^/]+)/.*\.csv", rri_name="RR")
        ],
    )

    with pytest.raises(ValueError, match="匹配到多个文件"):
        discover_hrv_inputs(tmp_path, inputs)


def test_missing_polar_side_is_rejected(tmp_path: Path):
    _write_csv(tmp_path / "device" / "坐_1" / "device.csv", ["RRI"], [[800]])
    inputs = HrvInputsRule(
        mode="separate",
        pair_key="pid",
        device=[
            HrvSourceRule(
                format="csv", path_regex=r"device/(?P<pid>[^/]+)/.*[.]csv", rri_name="RRI"
            )
        ],
        polar=[
            HrvSourceRule(format="csv", path_regex=r"polar/(?P<pid>[^/]+)/.*\.csv", rri_name="RR")
        ],
    )

    with pytest.raises(ValueError, match="配对不完整"):
        discover_hrv_inputs(tmp_path, inputs)


def test_too_few_beats_are_rejected(tmp_path: Path):
    _write_csv(tmp_path / "device" / "坐_1" / "device.csv", ["RRI"], [[800], [810], [820]])
    _write_csv(tmp_path / "polar" / "坐_1" / "polar.csv", ["RR"], [[800], [810], [820]])
    inputs = HrvInputsRule(
        mode="separate",
        pair_key="pid",
        device=[
            HrvSourceRule(
                format="csv", path_regex=r"device/(?P<pid>[^/]+)/.*[.]csv", rri_name="RRI"
            )
        ],
        polar=[
            HrvSourceRule(format="csv", path_regex=r"polar/(?P<pid>[^/]+)/.*\.csv", rri_name="RR")
        ],
    )

    record = discover_hrv_inputs(tmp_path, inputs)[0]
    with pytest.raises(ValueError, match="有效 RRI 不足"):
        load_pair_sequences(record)


def test_log_inline_parse_block_is_loaded_from_yaml(tmp_path: Path):
    values = _rr()
    _write_csv(tmp_path / "device" / "坐_1" / "device.csv", ["RRI"], [[v] for v in values])
    (tmp_path / "polar").mkdir()
    (tmp_path / "polar" / "坐_1.log").write_text(
        "".join(f"RR={value}\n" for value in values), encoding="utf-8"
    )
    rule_path = tmp_path / "hrv.yaml"
    rule_path.write_text(
        """
version: "1.0"
type: hrv
inputs:
  mode: separate
  pair_key: pid
  device:
    path_regex: 'device/(?P<pid>[^/]+)/.*[.]csv'
    format: csv
    rri_name: RRI
  polar:
    path_regex: 'polar/(?P<pid>[^/]+)[.]log'
    format: log
    parse:
      regex: 'RR=(?P<rr>[0-9.]+)'
      columns: [rr]
    rri_column: rr
criteria:
  - {metric: mae, op: "<", threshold: 15, pass_ratio: 1.0}
""",
        encoding="utf-8",
    )

    rule = RuleLoader.load_analysis_rule(str(rule_path)).hrv
    assert rule is not None
    record = discover_hrv_inputs(tmp_path, rule.inputs)[0]
    device, polar, _warnings = load_pair_sequences(record)

    assert device.tolist() == values
    assert polar.tolist() == values
