"""split 任意 CSV 布局：分割方式显式校验、多行信息区回填与 GH3220 等价性。"""

from pathlib import Path

import pandas as pd
import pytest

from health_tools.core.splitter import DataSplitter, validate_split_options
from health_tools.utils.csv_handler import CSVHandler, CSVLayout

# --- 分割方式校验 -----------------------------------------------------------


def test_validate_allows_legacy_default_without_header():
    """未显式指定 header 时不改变旧行为，空选项也合法。"""
    validate_split_options(None, None, None, None, None)


def test_validate_rejects_header_without_split_mode():
    with pytest.raises(ValueError, match="必须显式指定分割方式"):
        validate_split_options(3, None, None, None, None)


def test_validate_rejects_header_with_by_column_missing_value():
    with pytest.raises(ValueError, match="--column-value"):
        validate_split_options(3, "ts", None, None, None)


def test_validate_rejects_header_with_column_value_missing_column():
    with pytest.raises(ValueError, match="--by-column"):
        validate_split_options(3, None, None, 0, None)


def test_validate_rejects_header_with_by_time_missing_time_column():
    with pytest.raises(ValueError, match="--time-column"):
        validate_split_options(3, None, None, None, 60)


@pytest.mark.parametrize(
    "by_column, by_size, by_time",
    [
        ("ts", 10, None),
        ("ts", None, 60),
        (None, 10, 60),
        ("ts", 10, 60),
    ],
)
def test_validate_rejects_multiple_split_modes(by_column, by_size, by_time):
    with pytest.raises(ValueError, match="只能选择一种分割方式"):
        validate_split_options(3, by_column, by_size, 0, by_time)


def test_validate_accepts_header_with_by_size():
    validate_split_options(3, None, 10, None, None)


def test_validate_accepts_header_with_by_column_and_value():
    validate_split_options(3, "ts", None, 0, None)


def test_validate_rejects_data_start_not_after_header():
    with pytest.raises(ValueError, match="--data-start-row"):
        validate_split_options(3, None, 10, None, None, data_start_row=3)


# --- CSVLayout 行号解析 ------------------------------------------------------


def test_csv_layout_defaults_to_header_one():
    layout = CSVLayout.from_rules(None)

    assert layout.header_row == 1
    assert layout.data_start_row == 2
    assert layout.delimiter == ","


def test_csv_layout_explicit_header_defaults_data_start_to_header_plus_one():
    layout = CSVLayout.from_rules(None, header_row=3)

    assert layout.header_row == 3
    assert layout.data_start_row == 4


def test_csv_layout_explicit_values_override_chip_rule():
    from health_tools.models.rules import ChipRule

    rule = ChipRule(
        chip="gh3220",
        csv={"info_row": 1, "header_row": 2, "data_start_row": 3, "delimiter": ";"},
        columns=[],
    )

    layout = CSVLayout.from_rules(rule)
    assert layout.header_row == 2
    assert layout.data_start_row == 3
    assert layout.delimiter == ";"

    overridden = CSVLayout.from_rules(rule, header_row=5, delimiter=",")
    assert overridden.header_row == 5
    assert overridden.data_start_row == 6
    assert overridden.delimiter == ","


# --- 多行信息区读取与回填 ----------------------------------------------------


def test_read_header_lines_collects_every_row_before_header(tmp_path: Path):
    source = tmp_path / "data.csv"
    source.write_text("# device: GH3220\n# sn: A001\nTimeStamp,red,ir\n1,10,20\n", encoding="utf-8")

    layout = CSVLayout.from_rules(None, header_row=3)
    lines = CSVHandler().read_header_lines(source, layout)

    assert lines == ("# device: GH3220", "# sn: A001")


def test_read_header_lines_is_empty_when_header_is_first_row(tmp_path: Path):
    source = tmp_path / "data.csv"
    source.write_text("a,b\n1,2\n", encoding="utf-8")

    layout = CSVLayout.from_rules(None, header_row=1)

    assert CSVHandler().read_header_lines(source, layout) == ()


def test_read_layout_uses_declared_header_row(tmp_path: Path):
    source = tmp_path / "data.csv"
    source.write_text(
        "# device: GH3220\n# sn: A001\nTimeStamp,red,ir\n1,10,20\n2,11,21\n",
        encoding="utf-8",
    )

    layout = CSVLayout.from_rules(None, header_row=3)
    info_lines, frame = CSVHandler().read_layout(source, layout)

    assert info_lines == ("# device: GH3220", "# sn: A001")
    assert list(frame.columns) == ["TimeStamp", "red", "ir"]
    assert frame["TimeStamp"].tolist() == [1, 2]


def test_write_replays_all_info_lines(tmp_path: Path):
    target = tmp_path / "out.csv"
    frame = pd.DataFrame({"TimeStamp": [1], "red": [10]})

    CSVHandler().write(target, frame, info_lines=("# device: GH3220", "# sn: A001"))

    assert target.read_text(encoding="utf-8").splitlines() == [
        "# device: GH3220",
        "# sn: A001",
        "TimeStamp,red",
        "1,10",
    ]


def test_write_sanitizes_info_lines_against_formula_injection(tmp_path: Path):
    target = tmp_path / "out.csv"
    frame = pd.DataFrame({"a": [1]})

    CSVHandler().write(target, frame, info_lines=("=cmd", "@bad"))

    assert target.read_text(encoding="utf-8").splitlines()[0] == "'=cmd"


def test_write_without_info_lines_keeps_legacy_single_info(tmp_path: Path):
    from health_tools.models.rules import ChipRule

    rule = ChipRule(
        chip="gh3220",
        csv={"info_row": 1, "header_row": 2, "data_start_row": 3},
        columns=[],
    )
    target = tmp_path / "out.csv"

    CSVHandler(rule).write(target, pd.DataFrame({"a": [1]}), info="Version: GH3220")

    assert target.read_text(encoding="utf-8").splitlines() == ["Version: GH3220", "a", "1"]


# --- split 端到端 ------------------------------------------------------------

MULTI_INFO_CSV = (
    "# device: GH3220\n" "# sn: A001\n" "TimeStamp,red,ir\n" "1,10,20\n" "2,11,21\n" "3,12,22\n"
)


def test_split_header_replays_multi_line_info_into_every_chunk(tmp_path: Path):
    source = tmp_path / "data.csv"
    source.write_text(MULTI_INFO_CSV, encoding="utf-8")

    result = DataSplitter().split_file_result(source, tmp_path / "out", header_row=3, by_size=1)

    assert result.status == "OK"
    outputs = [Path(p) for p in result.output.split(";") if p]
    assert len(outputs) == 3
    for path in outputs:
        lines = path.read_text(encoding="utf-8").splitlines()
        assert lines[:3] == ["# device: GH3220", "# sn: A001", "TimeStamp,red,ir"]
        assert len(lines) == 4


def test_split_header_one_matches_legacy_layout(tmp_path: Path):
    source = tmp_path / "data.csv"
    source.write_text("a,b\n1,2\n3,4\n", encoding="utf-8")

    result = DataSplitter().split_file_result(source, tmp_path / "out", header_row=1, by_size=1)

    assert result.status == "OK"
    first = Path(result.output.split(";")[0])
    assert first.read_text(encoding="utf-8").splitlines() == ["a,b", "1,2"]


def test_split_skips_when_header_row_exceeds_file_lines(tmp_path: Path):
    source = tmp_path / "data.csv"
    source.write_text("a,b\n1,2\n", encoding="utf-8")

    result = DataSplitter().split_file_result(source, tmp_path / "out", header_row=9, by_size=1)

    assert result.status == "SKIP"
    assert result.reason == "格式不对"
    assert "header 行超出文件行数" in result.detail


def test_split_skips_when_no_data_after_header(tmp_path: Path):
    source = tmp_path / "data.csv"
    source.write_text("# info\na,b\n", encoding="utf-8")

    result = DataSplitter().split_file_result(source, tmp_path / "out", header_row=2, by_size=1)

    assert result.status == "SKIP"
    assert result.reason == "文件为空"
    assert "header 之后无数据行" in result.detail


def test_split_directory_replays_each_file_own_header(tmp_path: Path):
    """目录模式下每个文件按各自 header_row 解析，信息区互不串用。"""
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    (input_dir / "one.csv").write_text("# a\nTimeStamp,red,ir\n1,10,20\n", encoding="utf-8")
    (input_dir / "two.csv").write_text("# b\nts,x,y\n1,2,3\n4,5,6\n", encoding="utf-8")

    splitter = DataSplitter()
    files = splitter.split_directory(input_dir, tmp_path / "out", header_row=2, by_size=1)

    assert [r.status for r in splitter.last_collector.results].count("OK") == 2
    one = [p for p in files if p.name.startswith("one")]
    two = [p for p in files if p.name.startswith("two")]
    assert all(p.read_text(encoding="utf-8").splitlines()[0] == "# a" for p in one)
    assert all(p.read_text(encoding="utf-8").splitlines()[0] == "# b" for p in two)
    assert all(p.read_text(encoding="utf-8").splitlines()[1] == "TimeStamp,red,ir" for p in one)
    assert all(p.read_text(encoding="utf-8").splitlines()[1] == "ts,x,y" for p in two)


def test_split_directory_skips_file_whose_header_exceeds_lines(tmp_path: Path):
    input_dir = tmp_path / "input"
    input_dir.mkdir()
    (input_dir / "good.csv").write_text("# a\nTimeStamp,red\n1,10\n", encoding="utf-8")
    (input_dir / "short.csv").write_text("only one line\n", encoding="utf-8")

    splitter = DataSplitter()
    splitter.split_directory(input_dir, tmp_path / "out", header_row=2, by_size=1)

    statuses = {Path(r.input).name: (r.status, r.reason) for r in splitter.last_collector.results}
    assert statuses["good.csv"] == ("OK", "")
    assert statuses["short.csv"] == ("SKIP", "格式不对")


def test_split_supports_custom_delimiter_and_encoding(tmp_path: Path):
    source = tmp_path / "data.csv"
    source.write_text("# 设备\nid;val\n1;10\n2;20\n", encoding="gb18030")

    result = DataSplitter().split_file_result(
        source,
        tmp_path / "out",
        header_row=2,
        by_size=1,
        delimiter=";",
        encoding="gb18030",
    )

    assert result.status == "OK"
    outputs = [Path(p) for p in result.output.split(";") if p]
    assert len(outputs) == 2
    assert outputs[0].read_text(encoding="gb18030").splitlines() == ["# 设备", "id;val", "1;10"]


# --- GH3220 规则等价性 -------------------------------------------------------

GH3220_CSV = (
    "Version: GH3220\n"
    "TimeStamp,FRAME_ID,CH0,CH1\n"
    "0,0,100,200\n"
    "1,0,101,201\n"
    "2,0,102,202\n"
    "3,1,103,203\n"
)


def _read_all(outputs):
    return [Path(path).read_bytes() for path in outputs]


def test_split_header_row_equals_gh3220_chip_rule(tmp_path: Path):
    from health_tools.rules.loader import RuleLoader

    source = tmp_path / "gh3220.csv"
    source.write_text(GH3220_CSV, encoding="utf-8")

    chip_result = DataSplitter(RuleLoader.load_chip_rule("gh3220")).split_file_result(
        source, tmp_path / "by_chip", by_column="FRAME_ID", column_value=0
    )
    header_result = DataSplitter().split_file_result(
        source,
        tmp_path / "by_header",
        header_row=2,
        by_column="FRAME_ID",
        column_value=0,
    )

    assert chip_result.status == "OK"
    assert header_result.status == "OK"
    chip_outputs = sorted(Path(p) for p in chip_result.output.split(";") if p)
    header_outputs = sorted(Path(p) for p in header_result.output.split(";") if p)
    assert len(chip_outputs) == len(header_outputs) == 3
    assert _read_all(chip_outputs) == _read_all(header_outputs)


def test_split_multi_info_case_fixes_legacy_header_misalignment(tmp_path: Path):
    """旧实现把第 1 行当表头、第 2 行当数据导致解析失败；显式 header_row=3 后应正确。"""
    source = tmp_path / "data.csv"
    source.write_text(MULTI_INFO_CSV, encoding="utf-8")

    with pytest.raises(Exception):
        CSVHandler().read(source)

    _, fixed = CSVHandler().read_layout(source, CSVLayout.from_rules(None, header_row=3))

    assert list(fixed.columns) == ["TimeStamp", "red", "ir"]
    assert len(fixed) == 3


# --- API 层：校验、归一化与透传 ----------------------------------------------


def test_run_split_requires_explicit_by_column_with_header(tmp_path: Path):
    from health_tools.api import SplitRequest, run_split
    from health_tools.api.errors import RequestValidationError

    source = tmp_path / "data.csv"
    source.write_text(MULTI_INFO_CSV, encoding="utf-8")

    with pytest.raises(RequestValidationError, match="--column-value"):
        run_split(SplitRequest(source, tmp_path / "out", header_row=3, by_column="TimeStamp"))


def test_run_split_requires_split_mode_with_header(tmp_path: Path):
    from health_tools.api import SplitRequest, run_split
    from health_tools.api.errors import RequestValidationError

    source = tmp_path / "data.csv"
    source.write_text(MULTI_INFO_CSV, encoding="utf-8")

    with pytest.raises(RequestValidationError, match="必须显式指定分割方式"):
        run_split(SplitRequest(source, tmp_path / "out", header_row=3))


def test_run_split_rejects_multiple_modes(tmp_path: Path):
    from health_tools.api import SplitRequest, run_split
    from health_tools.api.errors import RequestValidationError

    source = tmp_path / "data.csv"
    source.write_text(MULTI_INFO_CSV, encoding="utf-8")

    with pytest.raises(RequestValidationError, match="只能选择一种分割方式"):
        run_split(
            SplitRequest(
                source,
                tmp_path / "out",
                header_row=3,
                by_column="TimeStamp",
                column_value=0,
                by_size=1,
            )
        )


def test_run_split_legacy_defaults_still_apply_without_header(tmp_path: Path):
    """未声明 header 时保留旧语义：省略 by_column/column_value 仍按 FRAME_ID=0 分割。"""
    from health_tools.api import SplitRequest, run_split

    source = tmp_path / "source.csv"
    source.write_text("FRAME_ID,x\n0,1\n0,2\n1,3\n", encoding="utf-8")

    result = run_split(SplitRequest(source, tmp_path / "out"))

    assert result.ok_count == 1
    assert len(result.artifacts) == 2


def test_run_split_replays_info_lines_through_api(tmp_path: Path):
    from health_tools.api import SplitRequest, run_split

    source = tmp_path / "data.csv"
    source.write_text(MULTI_INFO_CSV, encoding="utf-8")

    result = run_split(
        SplitRequest(
            source,
            tmp_path / "out",
            header_row=3,
            by_column="TimeStamp",
            column_value=2,
        )
    )

    assert result.ok_count == 1
    assert "信息区 2 行已回填" in result.items[0].detail
    first = Path(result.artifacts[0])
    assert first.read_text(encoding="utf-8").splitlines()[:2] == [
        "# device: GH3220",
        "# sn: A001",
    ]
