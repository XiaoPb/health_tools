from pathlib import Path

import pytest

from health_tools.core.converter import DataConverter
from health_tools.models.rules import ConvertRule


def test_convert_with_extra_source_alignment(tmp_path: Path):
    source_file = tmp_path / "sample.csv"
    source_file.write_text(
        "type,time,value\nHR,16:42:05,1\nHR,16:42:06,2\n",
        encoding="utf-8",
    )

    extra_file = tmp_path / "sample.txt"
    extra_file.write_text(
        "time,polar\n16:42:05,90\n16:42:06,91\n",
        encoding="utf-8",
    )

    rule = ConvertRule(
        column_mapping={"time": "TimeStamp", "value": "VALUE", "polar": "REF_RESULT0"}
    )
    rule.extra_source = {
        "suffix": ".txt",
        "csv": {"header_row": 1, "data_start_row": 2, "delimiter": ","},
        "align": {"left_on": "time", "right_on": "time"},
        "column_mapping": {"polar": "polar"},
    }

    converter = DataConverter(rule)
    import pandas as pd

    df = pd.read_csv(source_file)
    result = converter.convert(df, source_file=source_file)

    assert list(result["REF_RESULT0"]) == [90, 91]
    assert list(result["TimeStamp"]) == ["16:42:05", "16:42:06"]


def test_convert_with_extra_source_custom_align_columns(tmp_path: Path):
    source_file = tmp_path / "sample.csv"
    source_file.write_text(
        "device_time,value\n16:42:05,1\n16:42:06,2\n",
        encoding="utf-8",
    )

    extra_file = tmp_path / "gold.ref.csv"
    extra_file.write_text(
        "ref_time,hr\n16:42:05,100\n16:42:06,101\n",
        encoding="utf-8",
    )

    rule = ConvertRule(
        column_mapping={"device_time": "TimeStamp", "value": "VALUE", "gold_hr": "REF_RESULT0"}
    )
    rule.extra_source = {
        "pattern": "*.ref.csv",
        "csv": {"header_row": 1, "data_start_row": 2, "delimiter": ","},
        "align": {"left_on": "device_time", "right_on": "ref_time"},
        "column_mapping": {"hr": "gold_hr"},
    }

    converter = DataConverter(rule)
    import pandas as pd

    df = pd.read_csv(source_file)
    result = converter.convert(df, source_file=source_file)

    assert list(result["REF_RESULT0"]) == [100, 101]


def test_extra_source_pattern_skips_source_file_and_checks_required_columns(tmp_path: Path):
    source_file = tmp_path / "raw.csv"
    source_file.write_text("time,value\n15:06:01,1\n", encoding="utf-8")

    bad_extra = tmp_path / "bad_gold.csv"
    bad_extra.write_text("foo,bar\n15:06:01,99\n", encoding="utf-8")

    good_extra = tmp_path / "guest_6_27_26.csv"
    good_extra.write_text("时间, SpO2\n中国标准时间 15:06:01,97\n", encoding="utf-8")

    rule = ConvertRule(column_mapping={"time": "TimeStamp", "value": "VALUE", "gold_spo2": "REF"})
    rule.extra_source = {
        "pattern": "*.csv",
        "required_columns": ["时间"],
        "any_required_columns": ["SpO2", "O2 饱和度"],
        "csv": {"header_row": 1, "data_start_row": 2, "delimiter": ","},
        "align": {"left_on": "time", "right_on": "时间", "right_extract": r"(\d{2}:\d{2}:\d{2})"},
        "column_mapping": {"SpO2": "gold_spo2", "O2 饱和度": "gold_spo2"},
    }

    converter = DataConverter(rule)
    import pandas as pd

    df = pd.read_csv(source_file)
    result = converter.convert(df, source_file=source_file)

    assert list(result["REF"]) == [97]


def test_extra_source_align_extracts_time_from_chinese_timestamp(tmp_path: Path):
    source_file = tmp_path / "raw.csv"
    source_file.write_text("time,value\n15:06:01,1\n15:06:02,2\n", encoding="utf-8")

    extra_file = tmp_path / "guest_gold.csv"
    extra_file.write_text(
        "时间,O2 饱和度\n中国标准时间 15:06:01,97\n中国标准时间 15:06:02,98\n",
        encoding="utf-8",
    )

    rule = ConvertRule(column_mapping={"time": "TimeStamp", "gold_spo2": "REF_RESULT0"})
    rule.extra_source = {
        "pattern": "*.csv",
        "required_columns": ["时间"],
        "any_required_columns": ["SpO2", "O2 饱和度"],
        "csv": {"header_row": 1, "data_start_row": 2, "delimiter": ","},
        "align": {"left_on": "time", "right_on": "时间", "right_extract": r"(\d{2}:\d{2}:\d{2})"},
        "column_mapping": {"SpO2": "gold_spo2", "O2 饱和度": "gold_spo2"},
    }

    converter = DataConverter(rule)
    import pandas as pd

    df = pd.read_csv(source_file)
    result = converter.convert(df, source_file=source_file)

    assert list(result["REF_RESULT0"]) == [97, 98]


def test_extra_source_align_handles_trailing_empty_csv_field(tmp_path: Path):
    source_file = tmp_path / "raw.csv"
    source_file.write_text("time,value\n15:06:01,1\n15:06:02,2\n", encoding="utf-8")

    extra_file = tmp_path / "masimohealth.csv"
    extra_file.write_text(
        "会话, 指数, 时间戳, 日期, 时间, SpO2, 脉搏率, RRp, PVI, 血流灌注指数\n"
        '"1","1","1782464761","2026年6月26日 星期五","中国标准时间 15:06:01",'
        '"97","85","--","--","1.03",\n'
        '"1","2","1782464762","2026年6月26日 星期五","中国标准时间 15:06:02",'
        '"98","84","--","--","1.04",\n',
        encoding="utf-8",
    )

    rule = ConvertRule(column_mapping={"time": "TimeStamp", "gold_spo2": "REF_RESULT0"})
    rule.extra_source = {
        "pattern": "*.csv",
        "required_columns": ["时间"],
        "any_required_columns": ["SpO2", "O2 饱和度"],
        "csv": {"header_row": 1, "data_start_row": 2, "delimiter": ","},
        "align": {"left_on": "time", "right_on": "时间", "right_extract": r"(\d{2}:\d{2}:\d{2})"},
        "column_mapping": {"SpO2": "gold_spo2", "O2 饱和度": "gold_spo2"},
    }

    converter = DataConverter(rule)
    import pandas as pd

    df = pd.read_csv(source_file)
    result = converter.convert(df, source_file=source_file)

    assert list(result["REF_RESULT0"]) == [97, 98]
    assert converter.extra_source_align_errors == []


def test_extra_source_records_align_error_when_no_values_matched(tmp_path: Path):
    source_file = tmp_path / "raw.csv"
    source_file.write_text("time,value\n15:06:01,1\n15:06:02,2\n", encoding="utf-8")

    extra_file = tmp_path / "gold.csv"
    extra_file.write_text("time,spo2\n16:06:01,97\n16:06:02,98\n", encoding="utf-8")

    rule = ConvertRule(column_mapping={"time": "TimeStamp", "spo2_ref": "REF_SPO2"})
    rule.extra_source = {
        "name": "spo2_ref",
        "pattern": "gold.csv",
        "required_columns": ["time", "spo2"],
        "csv": {"header_row": 1, "data_start_row": 2, "delimiter": ","},
        "align": {"left_on": "time", "right_on": "time"},
        "column_mapping": {"spo2": "spo2_ref"},
    }

    converter = DataConverter(rule)
    import pandas as pd

    df = pd.read_csv(source_file)
    result = converter.convert(df, source_file=source_file)

    assert list(result["REF_SPO2"]) == [0, 0]
    assert converter.extra_source_align_errors == [
        {
            "input_file": str(source_file),
            "extra_source": "spo2_ref",
            "extra_file": str(extra_file),
            "left_on": "time",
            "right_on": "time",
            "mapped_columns": "spo2_ref",
            "reason": "找到对比文件，但根据对齐列合并后没有有效数据",
        }
    ]


def test_extra_source_does_not_record_align_error_when_values_matched(tmp_path: Path):
    source_file = tmp_path / "raw.csv"
    source_file.write_text("time,value\n15:06:01,1\n15:06:02,2\n", encoding="utf-8")

    extra_file = tmp_path / "gold.csv"
    extra_file.write_text("time,spo2\n15:06:01,97\n15:06:02,98\n", encoding="utf-8")

    rule = ConvertRule(column_mapping={"time": "TimeStamp", "spo2_ref": "REF_SPO2"})
    rule.extra_source = {
        "name": "spo2_ref",
        "pattern": "gold.csv",
        "required_columns": ["time", "spo2"],
        "csv": {"header_row": 1, "data_start_row": 2, "delimiter": ","},
        "align": {"left_on": "time", "right_on": "time"},
        "column_mapping": {"spo2": "spo2_ref"},
    }

    converter = DataConverter(rule)
    import pandas as pd

    df = pd.read_csv(source_file)
    result = converter.convert(df, source_file=source_file)

    assert list(result["REF_SPO2"]) == [97, 98]
    assert converter.extra_source_align_errors == []


def test_convert_with_multiple_extra_sources(tmp_path: Path):
    source_file = tmp_path / "raw.csv"
    source_file.write_text(
        "time,value\n15:06:01,1\n15:06:02,2\n",
        encoding="utf-8",
    )

    spo2_file = tmp_path / "spo2_ref.csv"
    spo2_file.write_text(
        "时间,O2 饱和度\n中国标准时间 15:06:01,97\n中国标准时间 15:06:02,98\n",
        encoding="utf-8",
    )

    hr_file = tmp_path / "hr_ref.csv"
    hr_file.write_text(
        "ref_time,hr\n15:06:01,80\n15:06:02,81\n",
        encoding="utf-8",
    )

    rule = ConvertRule(
        column_mapping={
            "time": "TimeStamp",
            "spo2_ref": "REF_SPO2",
            "hr_ref": "REF_HR",
        }
    )
    rule.extra_source = [
        {
            "pattern": "spo2_*.csv",
            "required_columns": ["时间"],
            "any_required_columns": ["SpO2", "O2 饱和度"],
            "csv": {"header_row": 1, "data_start_row": 2, "delimiter": ","},
            "align": {
                "left_on": "time",
                "right_on": "时间",
                "right_extract": r"(\d{2}:\d{2}:\d{2})",
            },
            "column_mapping": {"SpO2": "spo2_ref", "O2 饱和度": "spo2_ref"},
        },
        {
            "pattern": "hr_*.csv",
            "required_columns": ["ref_time", "hr"],
            "csv": {"header_row": 1, "data_start_row": 2, "delimiter": ","},
            "align": {"left_on": "time", "right_on": "ref_time"},
            "column_mapping": {"hr": "hr_ref"},
        },
    ]

    converter = DataConverter(rule)
    import pandas as pd

    df = pd.read_csv(source_file)
    result = converter.convert(df, source_file=source_file)

    assert list(result["REF_SPO2"]) == [97, 98]
    assert list(result["REF_HR"]) == [80, 81]


def test_convert_without_extra_source_does_not_search_or_warn(tmp_path: Path, caplog):
    import pandas as pd

    source_file = tmp_path / "raw.csv"
    source_file.write_text("time,value\n15:06:01,1\n", encoding="utf-8")

    rule = ConvertRule(column_mapping={"time": "TimeStamp", "value": "VALUE"})
    converter = DataConverter(rule)
    df = pd.read_csv(source_file)

    result = converter.convert(df, source_file=source_file)

    assert list(result["TimeStamp"]) == ["15:06:01"]
    assert list(result["VALUE"]) == [1]
    assert converter.extra_source_align_errors == []
    assert "未找到 extra_source 文件" not in caplog.text


def test_converter_returns_no_columns_when_rule_sources_do_not_match():
    import pandas as pd

    rule = ConvertRule(column_mapping={"time": "TimeStamp", "value": "VALUE"})
    converter = DataConverter(rule)
    df = pd.DataFrame({"foo": [1], "bar": [2]})

    result = converter.convert(df)

    assert result.empty
    assert list(result.columns) == []


def test_forward_fill_uses_previous_nonzero_value():
    import pandas as pd

    rule = ConvertRule(column_mapping={"frame": "FRAME_ID"})
    rule.forward_fill = ["FRAME_ID"]
    converter = DataConverter(rule)
    df = pd.DataFrame({"frame": [0, 10, 0, 0, 13]})

    result = converter.convert(df)

    assert list(result["FRAME_ID"]) == [0, 10, 10, 10, 13]


def test_convert_file_skips_output_when_rule_sources_do_not_match(tmp_path: Path):
    from health_tools.commands.convert import _convert_file

    input_file = tmp_path / "invalid.csv"
    output_file = tmp_path / "out.csv"
    input_file.write_text("foo,bar\n1,2\n", encoding="utf-8")

    rule = ConvertRule(column_mapping={"time": "TimeStamp", "value": "VALUE"})
    converter = DataConverter(rule)

    _convert_file(input_file, output_file, converter, None, None, verbose=False)

    assert not output_file.exists()


def test_convert_writes_extra_source_align_error_report(tmp_path: Path):
    from health_tools.commands.convert import (
        _convert_file,
        _write_extra_source_align_error_report,
    )

    input_file = tmp_path / "raw.csv"
    input_file.write_text("time,value\n15:06:01,1\n", encoding="utf-8")
    extra_file = tmp_path / "gold.csv"
    extra_file.write_text("time,spo2\n16:06:01,97\n", encoding="utf-8")
    output_file = tmp_path / "out" / "raw.csv"

    rule = ConvertRule(column_mapping={"time": "TimeStamp", "spo2_ref": "REF_SPO2"})
    rule.extra_source = {
        "name": "spo2_ref",
        "pattern": "gold.csv",
        "required_columns": ["time", "spo2"],
        "csv": {"header_row": 1, "data_start_row": 2, "delimiter": ","},
        "align": {"left_on": "time", "right_on": "time"},
        "column_mapping": {"spo2": "spo2_ref"},
    }
    converter = DataConverter(rule)

    _convert_file(input_file, output_file, converter, None, None, verbose=False)
    _write_extra_source_align_error_report(converter, output_file.parent)

    import pandas as pd

    report = pd.read_csv(output_file.parent / "extra_source_align_errors.csv")
    assert report.to_dict("records") == [
        {
            "input_file": str(input_file),
            "extra_source": "spo2_ref",
            "extra_file": str(extra_file),
            "left_on": "time",
            "right_on": "time",
            "mapped_columns": "spo2_ref",
            "reason": "找到对比文件，但根据对齐列合并后没有有效数据",
        }
    ]


def test_convert_results_table_hides_successes_when_not_verbose(capsys):
    from health_tools.commands.convert import _print_convert_results_table

    _print_convert_results_table(
        [
            {"status": "OK", "input": "in.csv", "output": "out.csv", "message": ""},
            {
                "status": "SKIP",
                "input": "bad.csv",
                "output": "bad_out.csv",
                "message": "不符合转换规则",
            },
        ],
        verbose=False,
    )

    output = capsys.readouterr().out

    assert "bad.csv" in output
    assert "in.csv" not in output


def test_convert_summary_groups_skip_reasons(capsys):
    from health_tools.commands.convert import _print_convert_summary

    _print_convert_summary(
        [
            {
                "status": "SKIP",
                "input": "bad.csv",
                "output": "bad_out.csv",
                "message": "不符合转换规则",
                "reason": "规则不匹配",
            },
            {
                "status": "FAIL",
                "input": "empty.csv",
                "output": "empty_out.csv",
                "message": "No columns to parse from file",
                "reason": "文件为空",
            },
        ],
        verbose=False,
    )

    output = capsys.readouterr().out
    assert "转换汇总" in output
    assert "规则不匹配" in output
    assert "文件为空" in output
    assert "bad.csv" not in output


def test_merge_and_convert_skips_files_that_do_not_match_rule(tmp_path: Path):
    from health_tools.commands.convert import _merge_and_convert

    input_dir = tmp_path / "input"
    input_dir.mkdir()
    (input_dir / "valid.csv").write_text("time,value\n1,10\n", encoding="utf-8")
    (input_dir / "invalid.csv").write_text("foo,bar\n9,99\n", encoding="utf-8")
    output_file = tmp_path / "merged.csv"

    rule = ConvertRule(column_mapping={"time": "TimeStamp", "value": "VALUE"})
    converter = DataConverter(rule)

    _merge_and_convert(input_dir, output_file, converter, None, None, None, None, verbose=False)

    import pandas as pd

    result = pd.read_csv(output_file)
    assert list(result.columns) == ["TimeStamp", "VALUE"]
    assert result.to_dict("records") == [{"TimeStamp": 1, "VALUE": 10}]


def test_convert_split_forward_fill_resets_at_frame_boundary():
    import pandas as pd

    rule = ConvertRule(column_mapping={"frame": "FRAME_ID", "value": "VALUE"})
    rule.forward_fill = ["FRAME_ID"]
    rule.split = {"by_column": "frame", "column_value": 0}
    converter = DataConverter(rule)
    df = pd.DataFrame({"frame": [0, 1, 2, 3, 0, 1, 2], "value": [10, 20, 30, 40, 50, 60, 70]})

    # 未逐段填充时第二段首个 0 会被上一帧末尾的 3 填充
    chunks = converter.convert_split(df)

    assert [list(chunk["FRAME_ID"]) for chunk in chunks] == [[0, 1, 2, 3], [0, 1, 2]]
    assert [list(chunk["VALUE"]) for chunk in chunks] == [
        [10, 20, 30, 40],
        [50, 60, 70],
    ]


def test_convert_split_combines_column_value_and_direction():
    import pandas as pd

    rule = ConvertRule(
        column_mapping={"frame_cnt": "FRAME_ID", "value": "VALUE"},
        split={
            "by_column": "frame_cnt",
            "column_value": 0,
            "column_direction": "increasing",
        },
    )
    converter = DataConverter(rule)
    frame = pd.DataFrame(
        {
            "frame_cnt": [0, 1, 500, 10, 11, 0, 1],
            "value": [1, 2, 3, 4, 5, 6, 7],
        }
    )

    chunks = converter.convert_split(frame)

    assert [chunk["FRAME_ID"].tolist() for chunk in chunks] == [
        [0, 1, 500],
        [10, 11],
        [0, 1],
    ]


def test_convert_split_by_size_returns_multiple_chunks():
    import pandas as pd

    rule = ConvertRule(column_mapping={"value": "VALUE"})
    rule.split = {"by_size": 2}
    converter = DataConverter(rule)
    df = pd.DataFrame({"value": [1, 2, 3, 4, 5]})

    chunks = converter.convert_split(df)

    assert [len(chunk) for chunk in chunks] == [2, 2, 1]


@pytest.mark.parametrize(
    "generator_path",
    [
        "health_tools.api.file_operations._generate_convert_template",
        "health_tools.commands.convert._generate_rule_template",
    ],
)
def test_convert_template_mentions_column_direction(generator_path, tmp_path: Path):
    from importlib import import_module

    from health_tools.models.rules import ChipRule

    module_name, function_name = generator_path.rsplit(".", 1)
    generator = getattr(import_module(module_name), function_name)
    output = tmp_path / f"{function_name}.yaml"
    chip_rule = ChipRule(
        chip="test",
        csv={"header_row": 1, "data_start_row": 2},
        columns=["FRAME_ID"],
    )

    generator(chip_rule, output, None)

    text = output.read_text(encoding="utf-8")
    assert "column_direction" in text
    assert "increasing" in text
    assert "decreasing" in text


def test_convert_split_without_split_config_returns_single_chunk():
    import pandas as pd

    rule = ConvertRule(column_mapping={"value": "VALUE"})
    converter = DataConverter(rule)

    chunks = converter.convert_split(pd.DataFrame({"value": [1, 2, 3]}))

    assert len(chunks) == 1
    assert list(chunks[0]["VALUE"]) == [1, 2, 3]


def test_convert_split_returns_empty_when_rule_does_not_match():
    import pandas as pd

    rule = ConvertRule(column_mapping={"time": "TimeStamp"})
    rule.split = {"by_size": 2}
    converter = DataConverter(rule)

    assert converter.convert_split(pd.DataFrame({"foo": [1]})) == []


def test_convert_split_by_time_segments():
    import pandas as pd

    rule = ConvertRule(column_mapping={"time": "TimeStamp", "frame": "FRAME_ID"})
    rule.split = {"by_time": 1.0, "time_column": "time"}
    converter = DataConverter(rule)
    df = pd.DataFrame(
        {
            "time": [
                "2024-01-01 00:00:00.000",
                "2024-01-01 00:00:00.500",
                "2024-01-01 00:00:01.000",
                "2024-01-01 00:00:01.500",
                "2024-01-01 00:00:03.000",
            ],
            "frame": [0, 1, 2, 3, 4],
        }
    )

    chunks = converter.convert_split(df)

    assert [list(chunk["FRAME_ID"]) for chunk in chunks] == [[0, 1], [2, 3], [4]]


def test_convert_split_without_split_matches_convert():
    import pandas as pd

    rule = ConvertRule(column_mapping={"frame": "FRAME_ID", "value": "VALUE"})
    rule.forward_fill = ["FRAME_ID"]
    converter = DataConverter(rule)
    df = pd.DataFrame({"frame": [0, 1, 2, 3], "value": [10, 0, 0, 40]})

    chunks = converter.convert_split(df)
    expected = converter.convert(df)

    assert len(chunks) == 1
    pd.testing.assert_frame_equal(chunks[0], expected)


def test_convert_split_drops_chunks_below_classify_min_rows(tmp_path: Path):
    from health_tools.api.file_operations import _convert_one
    from health_tools.api.models import ItemStatus

    source = tmp_path / "source.csv"
    source.write_text("frame,value\n0,10\n1,20\n2,30\n3,40\n4,50\n", encoding="utf-8")
    output_root = tmp_path / "output"
    destination = output_root / source.name
    rule = ConvertRule(
        column_mapping={"frame": "FRAME_ID", "value": "VALUE"},
        split={"by_size": 2},
        classify={"default": "kept", "filters": {"min_rows": 2}},
    )

    item = _convert_one(
        source,
        destination,
        DataConverter(rule),
        None,
        None,
        output_root=output_root,
    )

    assert item.status == ItemStatus.OK
    assert item.rows == 4
    assert (output_root / "kept" / "source_1.csv").exists()
    assert (output_root / "kept" / "source_2.csv").exists()
    assert not (output_root / "kept" / "source_3.csv").exists()


def test_convert_split_filters_serialized_size_and_keeps_original_index(tmp_path: Path):
    from health_tools.api.file_operations import _convert_one
    from health_tools.api.models import ItemStatus

    source = tmp_path / "source.csv"
    large = "x" * 800
    source.write_text(
        f"frame,payload\n0,a\n1,b\n0,{large}\n1,{large}\n",
        encoding="utf-8",
    )
    output_root = tmp_path / "output"
    destination = output_root / source.name
    rule = ConvertRule(
        column_mapping={"frame": "FRAME_ID", "payload": "PAYLOAD"},
        split={"by_column": "frame", "column_value": 0},
        classify={"default": "kept", "filters": {"min_size_kb": 1}},
    )

    item = _convert_one(
        source,
        destination,
        DataConverter(rule),
        None,
        None,
        output_root=output_root,
    )

    assert item.status == ItemStatus.OK
    assert item.rows == 2
    assert not (output_root / "kept" / "source_1.csv").exists()
    assert (output_root / "kept" / "source_2.csv").exists()


def test_convert_split_returns_skip_when_classify_filters_drop_all_chunks(tmp_path: Path):
    from health_tools.api.file_operations import _convert_one
    from health_tools.api.models import ItemStatus
    from health_tools.utils.errors import REASON_TOO_FEW_ROWS

    source = tmp_path / "source.csv"
    source.write_text("frame,value\n0,10\n1,20\n2,30\n", encoding="utf-8")
    output_root = tmp_path / "output"
    destination = output_root / source.name
    rule = ConvertRule(
        column_mapping={"frame": "FRAME_ID", "value": "VALUE"},
        split={"by_size": 2},
        classify={"default": "kept", "filters": {"min_rows": 3}},
    )

    item = _convert_one(
        source,
        destination,
        DataConverter(rule),
        None,
        None,
        output_root=output_root,
    )

    assert item.status == ItemStatus.SKIP
    assert item.reason == REASON_TOO_FEW_ROWS
    assert "行数不足" in item.detail
    assert list(output_root.rglob("*.csv")) == []
