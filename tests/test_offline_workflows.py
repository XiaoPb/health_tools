"""离线只读、TEE、转换与标定图表的合成样本测试。"""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import yaml

from health_tools.api import (
    ConvertRequest,
    OfflineCatalogRequest,
    OfflineRequest,
    run_convert,
    run_offline,
    run_offline_catalog,
)
from health_tools.api.errors import RequestValidationError
from health_tools.rules.loader import RuleLoader


def test_preflight_mixed_input(tmp_path):
    source = tmp_path / "input"
    nested = source / "nested"
    nested.mkdir(parents=True)
    rule = RuleLoader.load_chip_rule("gh3036")
    header = rule.delimiter.join(rule.columns)
    row = rule.delimiter.join(["0"] * len(rule.columns))
    good = source / "a.csv"
    bad = nested / "b.CSV"
    good.write_text(f"Version: test\n{header}\n{row}\n", encoding=rule.encoding)
    bad.write_text(f"Version: test\n{header}\n1.5{row[1:]}\n", encoding=rule.encoding)
    digest = hashlib.sha256(bad.read_bytes()).hexdigest()
    result = run_offline(OfflineRequest(source, tmp_path / "out", "gh3036", preflight=True))
    entries = json.loads(result.batch.artifacts[0].read_text(encoding="utf8"))
    assert [entry["status"] for entry in entries] == ["accepted", "rejected"]
    assert entries[1]["sha256"] == digest == hashlib.sha256(bad.read_bytes()).hexdigest()
    assert "int32" in entries[1]["reason"]


def test_tee_versions(tmp_path, monkeypatch):
    root = tmp_path / "tool root"
    root.mkdir()
    source = tmp_path / "input path"
    source.mkdir()
    (source / "sample.csv").write_text("original")
    (root / "TEE_Algorithm.exe").touch()
    (root / "goodix_spo2_net.c").touch()
    keys = ["bit_ctr", "accx", "accy", "accz", "ctr_en_flg"] + [f"key{i}" for i in range(5, 35)]
    (root / "debug_para.txt").write_text("\n".join(f"{k}=0x10" for k in keys), encoding="utf8")
    for version in (3, 7):
        (root / f"goodix_spo2_config_v{version}.c").write_text(
            "\n".join(f".param{i}={i}," for i in range(33)), encoding="utf8"
        )
    assert len(run_offline_catalog(OfflineCatalogRequest(tool_root=root)).versions) == 2
    called = []

    def runner(argv, **kwargs):
        called.append(argv)
        assert Path(argv[1]) != source
        assert (Path(argv[1]) / "sample.csv").read_text() == "original"
        (Path(argv[1]) / "sample.csv").write_text("changed")
        folder = tmp_path / "out" / f"goodix_spo2_config_v{3 if len(called)==1 else 7}"
        (folder / "a_result.csv").touch()
        (folder / "sta_performance_gather_test.csv").write_text("## performance ##\nMAE,4\n")
        return SimpleNamespace(returncode=0 if len(called) == 1 else 2)

    monkeypatch.setattr("health_tools.api.offline_tee.subprocess.run", runner)
    options = dict(
        input_path=source,
        tool_root=root,
        all_versions=True,
        tee_raw=False,
        tee_overrides=("39=11b",),
    )
    preview = run_offline(OfflineRequest(**options, output_path=tmp_path / "preview", dry_run=True))
    assert not called
    args = json.loads(preview.batch.artifacts[0].read_text(encoding="utf8"))["argv"]
    assert args == [
        str(root / "TEE_Algorithm.exe"),
        str(source),
        str(tmp_path / "preview" / "goodix_spo2_config_v3"),
        str(root / "goodix_spo2_net.c"),
        "69",
        "3",
        "4",
        "5",
        "0",
    ] + ["16"] * 30 + ["3"] + list(map(str, range(1, 33)))
    result = run_offline(OfflineRequest(**options, output_path=tmp_path / "out"))
    assert len(called) == 2 and result.batch.fail_count == 1
    assert called[0][2] != called[1][2]
    record = json.loads(
        (tmp_path / "out" / "goodix_spo2_config_v3" / "tee.json").read_text(encoding="utf8")
    )
    assert record["sta"] == record["result"] == 1
    assert (source / "sample.csv").read_text() == "original"
    assert record["sta_sections"]["sta_performance_gather_test.csv"]["performance"] == ["MAE,4"]


def test_convert_answers(tmp_path):
    source = tmp_path / "source.csv"
    source.write_text("id,hr\n1,80\n2,81\n", encoding="utf8")
    draft = tmp_path / "draft.yaml"
    final = tmp_path / "rule.yaml"

    def execute(stage, output, rule=None):
        return run_convert(ConvertRequest(source, output, rule, "gh3036", workflow=stage))

    execute("draft", draft)
    payload = yaml.safe_load(draft.read_text(encoding="utf8"))
    payload["column_mapping"] = {"id": "FRAME_ID", "hr": "ALGO_RESULT0"}
    draft.write_text(yaml.safe_dump(payload), encoding="utf8")
    with pytest.raises(RequestValidationError, match="确认映射"):
        execute("answers", final, str(draft))
    payload["confirmed"] = True
    draft.write_text(yaml.safe_dump(payload), encoding="utf8")
    execute("answers", final, str(draft))
    report = tmp_path / "check.json"
    execute("check", report, str(final))
    data = json.loads(report.read_text(encoding="utf8"))
    assert data["sample"][0]["ALGO_RESULT0"] == 80
    assert data["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()


def test_spo2_calibration(tmp_path):
    source = tmp_path / "a_result.csv"
    source.write_text(
        "time,refSpO2,chl0_netrvalue,chl0_netspo2,chl0_tdrvalue,skin,exposure\n"
        "1,98,0.5,97,1.0,A,10\n2,98,0.7,93,1.1,A,20\n",
        encoding="utf8",
    )
    signal = tmp_path / "signal.csv"
    signal.write_text("frameId,ac_pi_red,ac_pi_ir,accx,accy,accz\n1,8,4,1,2,3\n", encoding="utf8")
    config = tmp_path / "coef.c"
    config.write_text(".cali_coef_b2=0,.cali_coef_b1=-10000,.cali_coef_b0=990000,", encoding="utf8")
    for confirm in (False, True):
        output = tmp_path / str(confirm)
        run_offline(
            OfflineRequest(
                source,
                output,
                spo2_charts=True,
                signal_path=signal,
                calibration=config,
                curve_branch="b",
                confirm_branch=confirm,
                skin_column="skin",
                exposure_bins=(0, 30),
            )
        )
        levels = pd.read_csv(output / "0" / "levels.csv").set_index("route")
        assert levels.loc["net", "hit_3"] == 0.5
        assert levels.loc["td", "error_count"] == (2 if confirm else 0)
        assert (output / "0" / "calibration.png").exists()
        assert (output / "signal.png").exists()


def test_tee_dynamic_fields(tmp_path, monkeypatch):
    root = tmp_path / "tool"
    root.mkdir()
    source = tmp_path / "input"
    source.mkdir()
    (root / "TEE_Algorithm.exe").touch()
    (root / "goodix_spo2_net.c").touch()
    (root / "debug_para.txt").write_text("bit_ctr=71\n//unused=9\nother=-1")
    for version, count in enumerate((28, 31, 33)):
        body = ",\n".join(f".a{i}={i}" for i in range(count))
        (root / f"goodix_spo2_config_v{version}.c").write_text(
            "/* .ignored=17, */ const cfg external_cfg = {\n"
            + body
            + " // final\n};\nint x[]={1,2};"
        )

    def runner(argv, **kwargs):
        assert argv[4:6] == ["71", "-1"]
        assert argv[6:] == list(map(str, range(len(argv) - 6)))
        (Path(argv[2]) / "a_result.csv").touch()
        kwargs["stdout"].write(b"need para num:34\nimported algo config : (num=28)")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("health_tools.api.offline_tee.subprocess.run", runner)
    req = OfflineRequest(
        input_path=source, tool_root=root, all_versions=True, output_path=tmp_path / "out"
    )
    result = run_offline(req)
    assert result.batch.fail_count == 2
    records = [
        json.loads(p.read_text("utf8")) for p in sorted((tmp_path / "out").rglob("tee.json"))
    ]
    assert [r["argc"] for r in records] == [34, 37, 39]
    assert records[0]["algo_fields"][-1] == "a27"
    assert "数量不符" in records[1]["error"]


def test_tee_version_specific_files(tmp_path):
    root = tmp_path / "tool"
    source = tmp_path / "input"
    source.mkdir()
    for i in (1, 2):
        package = root / str(i)
        package.mkdir(parents=True)
        (package / "TEE_Algorithm.exe").touch()
        (package / "goodix_spo2_net.c").touch()
        (package / "debug_para.txt").write_text("\n".join(f"k{j}={j}" for j in range(i)))
        (package / f"goodix_spo2_config_v{i}.c").write_text(f".last={i}")
    result = run_offline(
        OfflineRequest(
            input_path=source,
            tool_root=root,
            all_versions=True,
            output_path=tmp_path / "out",
            dry_run=True,
        )
    )
    assert result.batch.fail_count == 0
    for i, p in enumerate(sorted(result.batch.artifacts), 1):
        record = json.loads(p.read_text("utf8"))
        argv = record["argv"]
        assert argv[4:] == list(map(str, range(i + 1)))
        for path in (argv[0], argv[3], record["debug"]):
            assert Path(path).parent == root / str(i)


def test_tee_rate_groups_check_each_version(tmp_path, monkeypatch):
    root = tmp_path / "tool"
    root.mkdir()
    source = tmp_path / "input"
    source.mkdir()
    (root / "TEE_Algorithm.exe").touch()
    (root / "goodix_spo2_net.c").touch()
    (root / "debug_para.txt").write_text("bit_ctr=71")
    for hz in (25, 50):
        (root / f"goodix_spo2_config_v{hz}.c").write_text(f".raw_fs={hz},")
        (source / f"{hz}.csv").write_text(
            "TimeStamp,FRAME_ID\n" + "".join(f"{i*1000//hz},{i}\n" for i in range(250))
        )
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv[-1])
        assert [p.stem for p in Path(argv[1]).glob("*.csv")] == [argv[-1]]
        (Path(argv[2]) / "a_result.csv").write_text("x\n1\n")
        kwargs["stdout"].write(b"need para num:6\nimported algo config : (num=1)")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("health_tools.api.offline_tee.subprocess.run", runner)
    req = OfflineRequest(
        input_path=source, tool_root=root, all_versions=True, output_path=tmp_path / "out"
    )
    result = run_offline(req)
    assert sorted(calls) == ["25", "50"]
    assert result.batch.fail_count == 2
    manifests = [json.loads(p.read_text("utf8")) for p in (tmp_path / "out").rglob("tee.json")]
    assert sorted(m["run_hz"] for m in manifests if not m["error"]) == [25, 50]
    assert all(m["run_hz"] is None for m in manifests if m["error"])
