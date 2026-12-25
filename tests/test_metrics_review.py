import pandas as pd
import pytest
from click.testing import CliRunner

from health_tools.cli import main
from health_tools.core.metrics.point import PointPolicy, select_points
from health_tools.core.vshb import read_vshb_result


@pytest.mark.parametrize(
    "strategy,expected",
    [
        ("first", None),
        ("last", 96),
        ("first_out", 94),
        ("first_after", 96),
        ("mean", 95),
        ("median", 95),
        ("steady", 94),
        ("all", 96),
    ],
)
def test_point_selection(strategy, expected):
    data = pd.DataFrame(
        dict(
            test_id=["a"] * 3,
            version=["v"] * 3,
            row_id=[1, 2, 3],
            time=[0, 15, 16],
            value=[0, 94, 96],
            ref=[95, None, 95],
        )
    )
    points = select_points(data, PointPolicy(strategy, after=16, steady=2, out_by=15))
    assert points.loc[points.output, "selected_value"].tolist()[-1:] == (
        [] if expected is None else [expected]
    )
    assert not select_points(data, PointPolicy(strategy, out_by=14)).output.any()


def test_multiple_sources(tmp_path):
    output = tmp_path / "summary.xlsx"
    for folder, value in [("a", 90), ("b", 100), ("c", 100)]:
        path = tmp_path / folder / "merged_results.csv"
        path.parent.mkdir()
        path.write_text(f"version,test_id,row_id,value,ref\nv,{value},1,{value},95\n")
    args = ["metrics", "--root", str(tmp_path), "--out", str(output)]
    result = CliRunner().invoke(main, args, catch_exceptions=False)
    assert result.exit_code == 0, result.output
    summary = pd.read_excel(output, sheet_name="概览").iloc[0]
    assert summary.sample_count == 2 and summary.mae == 5 and summary.total_tests == 2
    assert CliRunner().invoke(main, args + ["--max-error", "0"]).exit_code != 0
    assert CliRunner().invoke(main, args + ["--profiles", "unknown"]).exit_code != 0
    path.write_text("bad\n1\n")
    assert CliRunner().invoke(main, args).exit_code != 0
    assert pd.read_excel(output, sheet_name="来源").status.tolist() == ["完成", "完成", "失败"]


def test_review(tmp_path):
    for hand, online in [("左手", 110), ("右手", 111)]:
        path = tmp_path / "scene" / "person" / hand / "test.csv"
        path.parent.mkdir(parents=True)
        path.write_text(f"second,algo_hr,ref,fw\n0,100,100,{online}\n")
    old = tmp_path / "old.csv"
    row = ["0"] * 33
    row[1], row[2], row[29], row[30] = "90", "100", "120", "110"
    old.write_text(",".join(row))
    output = tmp_path / "review.xlsx"
    result = CliRunner().invoke(
        main,
        [
            "metrics",
            "--root",
            str(tmp_path),
            "--out",
            str(output),
            "--vshb",
            "--hand-min",
            "1",
            "--plot",
            str(tmp_path / "pairs.png"),
            "--comp-dir",
            str(tmp_path / "copy"),
        ],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    assert old.read_text() == ",".join(row)
    assert (tmp_path / "pairs.png").exists()
    details = pd.read_excel(output, sheet_name="明细")
    assert details.excluded.sum() == 3
    assert details[details.channel == "comp"].paired.sum() == 1
    restored = read_vshb_result(tmp_path / "copy" / old.name, positional_online_col=30)
    assert restored.comp.tolist() == [120]
    assert restored.online.tolist() == [110]


def test_spo2_versions(tmp_path):
    for version, values in {"v1": [94, 0, 95, 84], "v2": [90, 100, 85]}.items():
        for i, value in enumerate(values):
            path = (
                tmp_path / version / "tag" / "gh3036_data" / "A" / f"{i:04d}_person_{i}_result.csv"
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"time,fus_spo2,refSpO2,fwSpO2\n0,0,95,950000\n1,{value},,960000\n")
    output = tmp_path / "summary.xlsx"
    result = CliRunner().invoke(
        main,
        ["metrics", "--root", str(tmp_path), "--out", str(output), "--spo2-results"],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    summary = pd.read_excel(output, sheet_name="概览")
    versions = summary[summary.dimension == "version"].set_index("version")
    assert versions.total_tests.tolist() == [4, 4]
    assert versions.missing_files.tolist() == [0, 1]
    assert versions.output_rate.tolist() == [0.75, 0.75]
    assert versions.sample_count.tolist() == [3, 3]
    assert versions.lt95_of_out.tolist() == pytest.approx([2 / 3, 2 / 3])
    assert versions.mae.tolist() == pytest.approx([4, 20 / 3])
    assert versions.within_2.tolist() == pytest.approx([2 / 3, 0])
    assert versions.bias.tolist() == pytest.approx([-4, -10 / 3])
    detail = pd.read_excel(output, sheet_name="明细")
    assert detail.loc[detail.selected, "fw_scaled"].tolist() == [96] * 7
