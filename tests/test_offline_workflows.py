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
    options = dict(input_path=source, tool_root=root, all_versions=True, tee_overrides=("39=11b",))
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
