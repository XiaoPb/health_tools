import pandas as pd
import pytest

from health_tools.core.alignment import compare_outputs
from health_tools.core.sessions import sessionize


def test_sessions():
    df = pd.DataFrame(
        {
            "FRAME_ID": [6, 7, 0, 2, 2, 1, 0, 1],
            "TimeStamp": [0, 1, 2, 4, 5, 6, 0, 10],
            "reset": [0, 0, 0, 0, 0, 0, 1, 0],
        }
    )
    rows = sessionize(df, modulus=8, max_gap=3, reset_column="reset", allowed_missing=1)
    assert [r["reasons"] for r in rows] == [
        [],
        ["gap"],
        ["duplicate"],
        ["reverse"],
        ["reset"],
        ["time_gap"],
    ]
    assert rows[0]["wrap_rows"] == [2]
    assert rows[1]["missing"] == 1 and rows[1]["tolerated"]
    assert rows[-1]["session"] == 2
    assert [i for r in rows for i in range(r["start_row"], r["end_row"])] == list(range(8))


@pytest.mark.parametrize(
    "value,ok",
    [
        ("81", True),
        ("79", True),
        ("81.01", False),
        ("NaN", False),
        ("0", False),
        ("78.99999999999999999999999999", False),
    ],
)
def test_exact_alignment(value, ok):
    summary, rows = compare_outputs(
        "t",
        "hr",
        [1],
        [(1, 80, 2)],
        [(3, value, 3)],
        delay=2,
        delay_source="协议",
        invalid_codes=[0],
    )
    assert summary["passed"] is ok
    assert rows[0]["offline_key"] == "3" and rows[0]["key"] == "1"


def test_alignment_union():
    summary, rows = compare_outputs(
        "t",
        "ppi",
        [1, 2, 3, 4],
        [(1, 5, 1), (2, 10, 2), (2, 11, 3)],
        [(1, 7, 1), (3, 10, 2), (5, 5, 3)],
    )
    assert not summary["passed"] and summary["paired"] == 1
    assert summary["max_key"] == "1"
    assert len(rows) == 5 and rows[1]["online_row"] == "2|3"
    assert rows[3]["issues"] == "missing_online|missing_offline"
    assert "extra" in rows[4]["issues"]
    assert not compare_outputs("x", "spo2", [], [], [])[0]["passed"]
    with pytest.raises(ValueError):
        compare_outputs("x", "hr", [], [], [], delay=1)


def _case(tmp_path):
    pd.DataFrame({"f": [0, 1, 2], "t": [0, 40, 80], "p": [80, 81, 82], "r": [79, 80, 81]}).to_csv(
        tmp_path / "raw.csv", index=False
    )
    cfg = dict(
        chip="GH",
        version="1",
        build="a",
        channels={"p": "green"},
        scene_switches=["rest"],
        format="csv",
        sample_rate=25,
        samples_per_frame=1,
        time_base="ms",
        cadence=dict(start=0, stop=3, step=1),
        invalid_codes=[0],
        initialization="boot",
        parameters="v1",
        input_order=["f", "t", "p", "r"],
        online_source="p",
        source="log",
    )
    return dict(
        test_id="A",
        metric="hr",
        file="raw.csv",
        actual=cfg,
        target=cfg.copy(),
        session=dict(frame_column="f", time_column="t", max_gap=45),
        bounds=dict(first_frame=0, last_frame=2, count=3, first_time=0, last_time=80, source="log"),
        alignment=dict(online=dict(key="f", value="p")),
        subject="s",
        device="d",
        origin="boot",
        unit="bpm",
        time_unit="ms",
        time_column="t",
        prediction="p",
    )


def _run(tmp_path, cases, executor=None):
    import json

    from health_tools.api.preflight import run_preflight

    contract = tmp_path / "contract.json"
    contract.write_text(json.dumps({"tests": cases}), "utf8")
    return run_preflight(contract, tmp_path / "out", executor=executor)


def test_independent_reference_and_replay(tmp_path):
    case = _case(tmp_path)
    case["reference"] = dict(
        test_id="A",
        subject="s",
        device="d",
        origin="boot",
        unit="bpm",
        time_unit="ms",
        time_column="t",
        column="r",
        delay_ms=0,
        tolerance_ms=0,
        drift_ppm=0,
    )
    calls = []

    def execute(frame, cfg):
        calls.append(cfg["version"])
        return [(i, v, i + 1) for i, v in enumerate(frame.p)]

    records = _run(tmp_path, [case, dict(case, test_id="B", file="absent.csv")], execute)
    assert calls == ["1"]
    assert records[0]["reference"]["mae"] == "1"
    assert records[0]["alignment"]["passed"]
    assert records[1]["state"] == "failed"


def test_gate_blocks_every_unknown_or_conflicting_field(tmp_path):
    from health_tools.api.preflight import REQUIRED

    cases = []
    for key in REQUIRED:
        for missing in (True, False):
            case = _case(tmp_path)
            case["test_id"] = key + str(missing)
            if missing:
                del case["target"][key]
            else:
                case["target"][key] = "different"
            cases.append(case)
    calls = []
    results = _run(tmp_path, cases, lambda *args: calls.append(args))
    assert not calls
    assert all(r["alignment"]["state"] == "blocked" for r in results)


def test_resume_changed_source(tmp_path):
    from health_tools.api.preflight import run_preflight

    case = _case(tmp_path)
    del case["alignment"]
    results = _run(tmp_path, [case])
    contract = tmp_path / "contract.json"
    assert run_preflight(contract, tmp_path / "out", resume=True) == results
    (tmp_path / "raw.csv").write_text("changed")
    with pytest.raises(ValueError):
        run_preflight(contract, tmp_path / "out", resume=True)


def test_reused_alignment_provenance_and_cli(tmp_path):
    import json

    from click.testing import CliRunner

    from health_tools.api.preflight import digest
    from health_tools.commands.preflight import preflight_cmd, sessionize_cmd

    case = _case(tmp_path)
    raw = tmp_path / "raw.csv"
    offline = tmp_path / "offline.csv"
    offline.write_text("f,p\n0,81\n1,80\n2,83\n")
    case["alignment"]["offline"] = dict(
        file="offline.csv",
        key="f",
        value="p",
        provenance=dict(
            target=case["target"], source="log", input_hash=digest(raw), output_hash=digest(offline)
        ),
    )
    config = tmp_path / "contract.json"
    config.write_text(json.dumps({"tests": [case]}))
    runner = CliRunner()
    outcome = runner.invoke(preflight_cmd, ["-i", str(config), "-o", str(tmp_path / "ok")])
    assert outcome.exit_code == 0, outcome.output
    assert len(pd.read_csv(tmp_path / "ok/alignment.csv")) == 3
    offline.write_text("f,p\n0,80\n")
    outcome = runner.invoke(preflight_cmd, ["-i", str(config), "-o", str(tmp_path / "bad")])
    assert outcome.exit_code == 1 and "哈希" in (tmp_path / "bad/preflight.json").read_text("utf8")
    outcome = runner.invoke(
        sessionize_cmd,
        [
            "-i",
            str(raw),
            "-o",
            str(tmp_path / "segments.json"),
            "--frame-column",
            "f",
            "--time-column",
            "t",
        ],
    )
    assert outcome.exit_code == 0


@pytest.mark.parametrize(
    "failure", ["subject", "test_id", "origin", "device", "unit", "clock_source"]
)
def test_reference_blocked_independent_of_alignment(tmp_path, failure):
    case = _case(tmp_path)
    ref = dict(
        test_id="A",
        subject="s",
        device="d",
        origin="boot",
        unit="bpm",
        time_unit="ms",
        time_column="t",
        column="r",
        delay_ms=0,
        tolerance_ms=0,
        drift_ppm=0,
    )
    if failure == "clock_source":
        ref["delay_ms"] = 10
    else:
        ref[failure] = "wrong"
    case["reference"] = ref
    result = _run(
        tmp_path, [case], lambda frame, cfg: [(i, v, i + 1) for i, v in enumerate(frame.p)]
    )[0]
    assert result["alignment"]["passed"] and result["reference"]["state"] == "blocked"


def test_reference_time_scale_and_duplicates(tmp_path):
    case = _case(tmp_path)
    del case["alignment"]
    (tmp_path / "ref.csv").write_text("s,r\n0.01,80\n0.05,85\n0.05,86\n0.09,0\n")
    case["reference"] = dict(
        test_id="A",
        subject="s",
        device="d",
        origin="boot",
        unit="bpm",
        time_unit="s",
        time_column="s",
        column="r",
        delay_ms=10,
        tolerance_ms=0,
        drift_ppm=0,
        clock_source="sync",
        file="ref.csv",
    )
    result = _run(tmp_path, [case])[0]["reference"]
    assert result["samples"] == 1 and result["mae"] == "0"
    assert result["counts"] == {"paired": 1, "ambiguous": 1, "invalid_reference": 1}


def test_conversion_contract_and_independent_replay(tmp_path):
    from health_tools.api.preflight import digest

    case = _case(tmp_path)
    (tmp_path / "map.yaml").write_text(
        "target_chip: gh3036\ncolumn_mapping: {f: FRAME_ID, p: ALGO_RESULT0}\n"
    )
    case["conversion"] = dict(
        chip="gh3036", confirmed=True, source_hash=digest(tmp_path / "raw.csv"), rule="map.yaml"
    )
    records = _run(tmp_path, [case, {}, dict(case, test_id="B", prediction="r")])
    assert records[0]["conversion"]["state"] == "completed"
    assert records[0]["conversion"]["row_mapping"][0]["rows"] == 3
    assert records[1]["state"] == "failed"
    assert records[2]["conversion"]["state"] == "blocked"


def test_matching_input_skips_conversion(tmp_path, monkeypatch):
    from health_tools.rules.loader import RuleLoader

    chip = RuleLoader.load_chip_rule("gh3036")
    data = pd.DataFrame(0, index=[0], columns=chip.columns)
    data.to_csv(tmp_path / "source.csv", index=False)
    monkeypatch.setattr(
        "health_tools.api.convert_workflow.check_rule", lambda *args: pytest.fail("不能试转")
    )
    case = dict(test_id="test", metric="spo2", file="source.csv", conversion=dict(chip="gh3036"))
    assert _run(tmp_path, [case])[0]["conversion"]["state"] == "not_needed"


def test_mapping_first_difference(tmp_path):
    frame = pd.DataFrame(
        dict(FRAME_ID=range(400), TimeStamp=range(400), ir=500, wrong=[500] * 300 + [0] * 100)
    )
    frame.to_csv(tmp_path / "raw.csv", index=False)
    frame.rename(columns={"wrong": "channel"})[["FRAME_ID", "channel"]].to_csv(
        tmp_path / "out.csv", index=False
    )
    case = dict(
        test_id="A",
        metric="spo2",
        file="raw.csv",
        mapping_check=dict(
            file="out.csv",
            test_id="A",
            source="confirmed rule",
            keys=["FRAME_ID"],
            columns=[dict(expected="ir", actual="wrong", target="channel")],
        ),
    )
    record = _run(tmp_path, [case])[0]
    assert record["mapping_check"]["first_difference"] == "300"
    detail = pd.read_csv(tmp_path / "out/mapping_check.csv").iloc[0]
    assert detail["count"] == 100 and detail["status"] == "confirmed_wrong_column"


def test_hrv_wave_event_trace(tmp_path):
    import numpy as np

    t = np.arange(200)
    pd.DataFrame(
        dict(FRAME_ID=t, TimeStamp=t * 40, green=100 + 20 * np.sin(2 * np.pi * t / 25))
    ).to_csv(tmp_path / "signal.csv", index=False)
    (tmp_path / "events.csv").write_text(
        "record,side,event_id,pair_id,anchor_ms,reason\nA,device,1,1,2240,\n"
    )
    case = dict(
        test_id="A",
        metric="ppi",
        file="signal.csv",
        wave_events=dict(
            file="events.csv",
            test_id="A",
            record="A",
            clock_source="sync",
            sample_rate=25,
            tolerance_ms=80,
            time_ms="TimeStamp",
            green="green",
        ),
    )
    result = _run(tmp_path, [case])[0]
    assert result["wave_events"]["counts"] == {"matched": 1}
    assert pd.read_csv(tmp_path / "out/wave_events.csv").iloc[0]["peak_row"] == 56


def test_truncated_clipped_no_reference_still_diagnosed(tmp_path):
    from copy import deepcopy

    case = _case(tmp_path)
    case.update(metric="spo2", signal=dict(full_scale=100))
    for cfg in (case["actual"], case["target"]):
        cfg.update(channels={"r": "red"})
    frame = pd.read_csv(tmp_path / "raw.csv")
    frame.loc[1:, "r"] = 100
    frame.iloc[1:].to_csv(tmp_path / "raw.csv", index=False)
    normal = deepcopy(case)
    normal["test_id"] = "normal"
    del normal["alignment"]
    calls = []
    records = _run(tmp_path, [normal, case], lambda *args: calls.append(args))
    assert not calls
    assert [r["alignment"]["state"] for r in records] == ["not_requested", "blocked"]
    for r in records:
        assert r["integrity"] == "incomplete_continuous"
        assert "无金标" in r["reference"]["reason"]
        assert r["valid_outputs"] == 2
        channel = r["windows"][0]["channels"]["r"]
        assert channel["status"] == "clipped"
        assert channel["clipped_ranges"][0]["first_frame"] == "1"
        assert channel["clipped_ranges"][0]["last_frame"] == "2"


def test_protocol_identifies_missing_both():
    rows = [(i, 90, i) for i in range(1, 101) if i != 37]
    result, _ = compare_outputs("A", "spo2", range(1, 101), rows, rows)
    assert result["expected"] == 100 and result["paired"] == 99
    assert not result["passed"] and result["first_issue"] == "37"
    assert result["max_abs_diff"] == "0"


@pytest.mark.parametrize(
    "problem", ["delay", "time", "unit", "channel", "count", "boundary", "tolerance"]
)
def test_invalid_protocol_never_calls_executor(tmp_path, problem):
    case = _case(tmp_path)
    if problem == "delay":
        case["alignment"]["comparison"] = {"delay": 1}
    elif problem == "time":
        for cfg in (case["actual"], case["target"]):
            cfg["sample_rate"] = 20
    elif problem == "unit":
        case["time_unit"] = "s"
    elif problem == "channel":
        for cfg in (case["actual"], case["target"]):
            cfg["channels"] = {"absent": "ir"}
    elif problem == "count":
        case["bounds"]["count"] = 10
    elif problem == "boundary":
        del case["bounds"]
    else:
        case["alignment"]["comparison"] = {"tolerance": 3}
    calls = []
    result = _run(tmp_path, [case], lambda *args: calls.append(args))[0]
    assert not calls and result["alignment"]["state"] == "blocked"


def test_reference_freeze_with_explicit_threshold(tmp_path):
    case = _case(tmp_path)
    del case["alignment"]
    frame = pd.read_csv(tmp_path / "raw.csv")
    frame["r"] = 90
    frame.to_csv(tmp_path / "raw.csv", index=False)
    case["reference"] = dict(
        test_id="A",
        subject="s",
        device="d",
        origin="boot",
        unit="bpm",
        time_unit="ms",
        time_column="t",
        column="r",
        delay_ms=0,
        tolerance_ms=0,
        drift_ppm=0,
        freeze_ms=80,
    )
    result = _run(tmp_path, [case])[0]["reference"]
    assert result["samples"] == 0 and result["mae"] is None
    assert result["counts"] == {"frozen_reference": 3}
