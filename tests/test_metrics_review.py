import pandas as pd
import pytest
from click.testing import CliRunner

from health_tools.cli import main
from health_tools.core.metrics.point import PointPolicy, select_points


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
