"""HRV 输入声明与序列读取测试。"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from health_tools.core.hrv.inputs import discover_hrv_inputs, load_pair_sequences
from health_tools.core.hrv.models import HrvInputs, HrvPair, HrvSource


def _write_csv(path: Path, headers, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


def _rr(count: int = 20, start: int = 800) -> list[float]:
    return [float(start + index) for index in range(count)]


def test_prealigned_discovery_uses_configured_columns_and_base(tmp_path: Path):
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
    inputs = HrvInputs(
        mode="prealigned",
        glob="**/*_prealigned.csv",
        name_suffix="_prealigned",
        use_polar_base=True,
    )
    records = discover_hrv_inputs(tmp_path, inputs)

    assert [record.name for record in records] == ["坐_1", "躺_1"]
    assert [record.category for record in records] == ["坐", "躺"]
    assert records[0].polar_base_column == "polar_base"
    device, polar, _warnings = load_pair_sequences(records[0])
    assert device.tolist() == values
    assert polar.tolist() == [value + 20 for value in values]


def test_separate_csv_and_log_pairs(tmp_path: Path):
    values = _rr()
    _write_csv(tmp_path / "device.csv", ["RRI"], [[value] for value in values])
    (tmp_path / "polar.log").write_text(
        "".join(f"RR: {value}\n" for value in values), encoding="utf-8"
    )
    pair = HrvPair(
        name="坐_1",
        device=HrvSource(format="csv", path="device.csv", rri_name="RRI"),
        polar=HrvSource(format="log", path="polar.log", rri_name="rri", regex=r"RR: (?P<rri>\d+)"),
    )
    record = discover_hrv_inputs(tmp_path, HrvInputs(mode="separate", pairs=(pair,)))[0]

    device, polar, warnings = load_pair_sequences(record)

    assert device.tolist() == values
    assert polar.tolist() == values
    assert warnings == []


def test_chip_frames_filter_by_sample_rate_phase(tmp_path: Path):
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
        tmp_path / "frames.csv",
        ["frame_cnt", "rri[0]", "rri[1]", "rri[2]", "rri[3]", "rri_valid_num"],
        rows,
    )
    _write_csv(tmp_path / "polar.csv", ["RR"], [[value] for value in values])
    pair = HrvPair(
        name="坐_1",
        device=HrvSource(format="chip", path="frames.csv", sample_rate=25),
        polar=HrvSource(format="csv", path="polar.csv", rri_name="RR"),
    )
    record = discover_hrv_inputs(tmp_path, HrvInputs(mode="separate", pairs=(pair,)))[0]

    device, _polar, warnings = load_pair_sequences(record)

    assert device.tolist() == values
    assert warnings == []


def test_chip_frames_can_use_explicit_phase(tmp_path: Path):
    values = _rr()
    rows = [[index * 25, int(value), 0, 0, 0, 1] for index, value in enumerate(values)]
    _write_csv(
        tmp_path / "frames.csv",
        ["frame_cnt", "rri[0]", "rri[1]", "rri[2]", "rri[3]", "rri_valid_num"],
        rows,
    )
    _write_csv(tmp_path / "polar.csv", ["RR"], [[value] for value in values])
    pair = HrvPair(
        name="坐_1",
        device=HrvSource(format="chip", path="frames.csv", sample_rate=25, phase=0),
        polar=HrvSource(format="csv", path="polar.csv", rri_name="RR"),
    )
    record = discover_hrv_inputs(tmp_path, HrvInputs(mode="separate", pairs=(pair,)))[0]

    device, polar, _warnings = load_pair_sequences(record)

    assert device.tolist() == values
    assert polar.tolist() == values


def test_chip_frames_raise_when_phase_cannot_be_inferred(tmp_path: Path):
    rows = [[frame, 800, 0, 0, 0, 1] for frame in range(20)]
    _write_csv(
        tmp_path / "frames.csv",
        ["frame_cnt", "rri[0]", "rri[1]", "rri[2]", "rri[3]", "rri_valid_num"],
        rows,
    )
    _write_csv(tmp_path / "polar.csv", ["RR"], [[value] for value in _rr()])
    pair = HrvPair(
        name="坐_1",
        device=HrvSource(format="chip", path="frames.csv", sample_rate=25),
        polar=HrvSource(format="csv", path="polar.csv", rri_name="RR"),
    )
    record = discover_hrv_inputs(tmp_path, HrvInputs(mode="separate", pairs=(pair,)))[0]

    with pytest.raises(ValueError, match="无法从帧号推断"):
        load_pair_sequences(record)


def test_polar_txt_filters_contact_and_range(tmp_path: Path):
    values = _rr()
    lines = ["HR, RR, MS, SC"]
    lines.extend(f"70, {value}, 1000, 1" for value in values)
    lines.append("70, 900, 2000, 0")
    lines.append("70, 100, 3000, 1")
    (tmp_path / "HR_1.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    _write_csv(tmp_path / "device.csv", ["RRI"], [[value] for value in values])
    pair = HrvPair(
        name="坐_1",
        device=HrvSource(format="csv", path="device.csv", rri_name="RRI"),
        polar=HrvSource(format="polar_txt", path="HR_1.txt"),
    )
    record = discover_hrv_inputs(tmp_path, HrvInputs(mode="separate", pairs=(pair,)))[0]

    device, polar, warnings = load_pair_sequences(record)

    assert device.tolist() == values
    assert polar.tolist() == values
    assert any("接触失败" in warning for warning in warnings)
    assert any("范围剔除" in warning for warning in warnings)


def test_missing_rri_column_reports_existing_columns(tmp_path: Path):
    _write_csv(tmp_path / "device.csv", ["other"], [[800]])
    _write_csv(tmp_path / "polar.csv", ["RR"], [[800]])
    pair = HrvPair(
        name="坐_1",
        device=HrvSource(format="csv", path="device.csv", rri_name="RRI"),
        polar=HrvSource(format="csv", path="polar.csv", rri_name="RR"),
    )
    record = discover_hrv_inputs(tmp_path, HrvInputs(mode="separate", pairs=(pair,)))[0]

    with pytest.raises(ValueError, match="缺少 RRI 列"):
        load_pair_sequences(record)


def test_ambiguous_glob_is_rejected(tmp_path: Path):
    _write_csv(tmp_path / "a.csv", ["RRI"], [[800]])
    _write_csv(tmp_path / "b.csv", ["RRI"], [[810]])
    _write_csv(tmp_path / "polar.csv", ["RR"], [[800]])
    pair = HrvPair(
        name="坐_1",
        device=HrvSource(format="csv", glob="*.csv", rri_name="RRI"),
        polar=HrvSource(format="csv", path="polar.csv", rri_name="RR"),
    )

    with pytest.raises(ValueError, match="匹配到多个文件"):
        discover_hrv_inputs(tmp_path, HrvInputs(mode="separate", pairs=(pair,)))


def test_too_few_beats_are_rejected(tmp_path: Path):
    _write_csv(tmp_path / "device.csv", ["RRI"], [[800], [810], [820]])
    _write_csv(tmp_path / "polar.csv", ["RR"], [[800], [810], [820]])
    pair = HrvPair(
        name="坐_1",
        device=HrvSource(format="csv", path="device.csv", rri_name="RRI"),
        polar=HrvSource(format="csv", path="polar.csv", rri_name="RR"),
    )
    record = discover_hrv_inputs(tmp_path, HrvInputs(mode="separate", pairs=(pair,)))[0]

    with pytest.raises(ValueError, match="有效 RRI 不足"):
        load_pair_sequences(record)
