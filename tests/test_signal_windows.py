"""运动、波形和逐拍证据的合成回归。"""

import numpy as np
import pandas as pd
import pytest

from health_tools.core.analysis.raw import analyze_raw_file
from health_tools.core.hrv.pipeline import run_hrv_analysis
from health_tools.models.rules import AnalysisRule, HrvInputsRule, HrvReportsRule, HrvRule


def _signals():
    t = np.arange(400) / 25
    noise = 0.01 * np.sin(2 * np.pi * t)
    return pd.DataFrame(
        dict(
            X=noise,
            Y=noise,
            Z=1 + noise,
            TimeStamp=t * 1000,
            FRAME_ID=np.arange(400),
            green=100 + 10 * np.sin(2 * np.pi * 1.5 * t),
        )
    )


def _analyze(tmp_path, frame, **kwargs):
    path = tmp_path / "source.csv"
    frame.to_csv(path, index=False)
    rule = AnalysisRule(
        columns=dict(acc=["X", "Y", "Z"], timestamp="TimeStamp", green="green"),
        sampling=dict(
            acc_unit="g",
            acc_normal_axis=[0, 0, 1],
            acc_range_g=2,
            acc_synchronous=True,
            sample_rate=25,
            timestamp_unit="ms",
        ),
    )
    return analyze_raw_file(path, rule, "hr", **kwargs)[0]


@pytest.mark.parametrize(
    "case", ["missing", "empty", "zero", "constant", "scale", "saturation", "delay"]
)
def test_invalid_acc(tmp_path, case):
    data = _signals()
    if case == "missing":
        data = data.drop(columns="Y")
    elif case == "delay":
        data["TimeStamp"] *= 1.25
    else:
        data[["X", "Y", "Z"]] = dict(empty=np.nan, zero=0, constant=1, scale=1000, saturation=2)[
            case
        ]
    output = _analyze(tmp_path, data)
    assert output["features"]["scene"] == "unknown"
    assert output["features"]["motion_rms"] is None
    assert output["metrics"]["mae"] is None
    assert output["features"]["signal_windows"][0]["channels"]["green"]["cycles"] > 2


def test_motion_and_orientation(tmp_path):
    data = _signals()
    data[["X", "Z"]] = data[["Z", "X"]].to_numpy()
    data.loc[200:, "Z"] += 0.3 * np.sin(2 * np.pi * 1.5 * data.loc[200:, "TimeStamp"] / 1000)
    features = _analyze(tmp_path, data, scene_override="static")["features"]
    assert features["scene_conflict"]
    assert features["measured_scene"] == "mixed"
    assert features["motion_fractions"]["static"] == 0.5
    first, second = features["signal_windows"]
    assert first["orientation"] == "deviation"
    assert second["state"] == "dynamic"
    assert second["frequency_evidence"]["harmonic_matches"] == {"green": 1}


def test_break_and_flat(tmp_path):
    data = _signals()
    data.loc[100:, "FRAME_ID"] += 1
    data.loc[:99, "green"] = 0
    windows = _analyze(tmp_path, data)["features"]["signal_windows"]
    assert windows[0]["end_row"] == 100
    assert windows[0]["channels"]["green"]["status"] == "flat"
    assert windows[1]["start_row"] == 100
    assert min(windows[1]["channels"]["green"]["peak_rows"]) > 125


def test_prealigned_events(tmp_path):
    data = pd.DataFrame(
        dict(
            device=np.full(25, 0.8),
            polar_raw=np.full(25, 800),
            a=np.arange(25) * 800 + 100,
            b=np.arange(25) * 800,
        )
    )
    data.loc[5, "device"] = np.nan
    data.loc[8, "a"] = data.loc[7, "a"]
    data.to_csv(tmp_path / "pair.csv", index=False)
    rule = HrvRule(
        inputs=HrvInputsRule(
            path_regex=r"(?P<name>pair)\.csv",
            device_unit="s",
            device_timestamp="a",
            polar_timestamp="b",
        ),
        reports=HrvReportsRule(charts=False, xlsx=False),
    )
    result = run_hrv_analysis(tmp_path, rule, tmp_path / "out", report="markdown")
    record = result.summary.records[0]
    assert record.n == 23
    assert record.trace["segments"][0]["delay_ms"] == 100
    assert record.trace["device"]["raw"] == 25
    events = pd.read_csv(result.events_path)
    assert len(events) == 50
    assert events.loc[events.reason == "重复上报", "row"].tolist() == [9]
    assert events.retained.sum() == 46
    assert events.loc[events.retained, "pair_id"].value_counts().eq(2).all()
