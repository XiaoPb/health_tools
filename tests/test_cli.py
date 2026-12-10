"""CLI 命令测试。"""

import click
import pytest
from click.testing import CliRunner

from health_tools import config as config_module
from health_tools.cli import main
from health_tools.commands.accuracy_options import accuracy_options
from health_tools.commands.config import config_cmd
from health_tools.commands.plot import _parse_time_range


def test_cli_help():
    runner = CliRunner()
    result = runner.invoke(main, ["--help"])
    assert result.exit_code == 0
    assert "ghealth_tool" in result.output or "Usage" in result.output


def test_cli_help_lists_aliases_without_loading_commands():
    runner = CliRunner()
    result = runner.invoke(main, ["--help"])
    assert result.exit_code == 0
    assert "parse (p)" in result.output
    assert "convert (cv)" in result.output


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0-10", (0.0, 10.0)), (" 1.5 - 2.5 ", (1.5, 2.5))],
)
def test_plot_time_range_parser_accepts_seconds(value, expected):
    assert _parse_time_range(value) == expected


@pytest.mark.parametrize("value", ["", "10", "10-5", "-1-5", "1-nan", "1-inf"])
def test_plot_time_range_parser_rejects_invalid_bounds(value):
    with pytest.raises(click.BadParameter, match="START-END"):
        _parse_time_range(value)


def test_cli_version():
    runner = CliRunner()
    result = runner.invoke(main, ["--version"])
    assert result.exit_code == 0
    assert "ghealth_tool" in result.output


def test_cfg_add_chip_rule_subcommand(monkeypatch, tmp_path):
    config_dir = tmp_path / ".ghealth_tools"
    monkeypatch.setattr(config_module, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(config_module, "CONFIG_FILE", config_dir / "config.yaml")
    monkeypatch.setattr(config_module, "DEFAULT_RULES_DIR", config_dir / "rules")
    monkeypatch.setattr(config_module, "_config_cache", None)
    config_module.save_config({"rules_dir": str(config_dir / "rules")})
    source = tmp_path / "custom.yaml"
    source.write_text(
        "version: '1'\nchip: custom\ncsv: {header_row: 0, data_start_row: 1}\ncolumns: [TIME]\n",
        encoding="utf-8",
    )

    result = CliRunner().invoke(config_cmd, ["add", "--chip", str(source)])

    assert result.exit_code == 0, result.output
    assert (config_dir / "rules" / "chip" / "custom.yaml").exists()


def test_cfg_show_prints_offline_versions_and_rule_catalog(monkeypatch, tmp_path):
    config_dir = tmp_path / ".ghealth_tools"
    rules_dir = config_dir / "rules"
    default_rules_dir = config_dir / "default-rules"
    default_rules_dir.mkdir(parents=True)
    rule_files = {
        "chip": "catalog_chip.yaml",
        "parse": "parse.yaml",
        "classify": "classify.yaml",
        "convert": "convert.yaml",
        "evaluate": "evaluate.yaml",
        "analysis": "analysis.yaml",
        "check": "check.yaml",
    }
    for rule_type in rule_files:
        (rules_dir / rule_type).mkdir(parents=True)
    for rule_type, filename in rule_files.items():
        content = "chip: catalog-chip\n" if rule_type == "chip" else "{}\n"
        (rules_dir / rule_type / filename).write_text(content, encoding="utf-8")
    monkeypatch.setattr(config_module, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(config_module, "CONFIG_FILE", config_dir / "config.yaml")
    monkeypatch.setattr(config_module, "DEFAULT_RULES_DIR", default_rules_dir)
    monkeypatch.setattr(config_module, "_config_cache", None)
    config_module.save_config(
        {
            "rules_dir": str(rules_dir),
            "offline_versions": {"gh3036": {"versions": {"exclusive": ["v1"]}, "default": "v1"}},
        }
    )

    result = CliRunner().invoke(config_cmd, ["--show"])

    assert result.exit_code == 0, result.output
    assert "gh3036" in result.output
    assert "v1" in result.output
    assert "规则目录:" in result.output
    assert "支持芯片:" in result.output
    assert "    catalog-chip: catalog_chip.yaml" in result.output
    expected_groups = [
        "    chip（芯片）: catalog_chip.yaml",
        "    parse（解析）: parse.yaml",
        "    classify（分类）: classify.yaml",
        "    convert（转换）: convert.yaml",
        "    evaluate（评估）: evaluate.yaml",
        "    analysis（分析）: analysis.yaml",
        "    check（检查）: check.yaml",
    ]
    for group in expected_groups:
        assert group in result.output
    positions = [result.output.index(group) for group in expected_groups]
    assert positions == sorted(positions)


def test_cfg_show_prints_legacy_offline_versions(monkeypatch, tmp_path):
    config_dir = tmp_path / ".ghealth_tools"
    rules_dir = config_dir / "rules"
    monkeypatch.setattr(config_module, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(config_module, "CONFIG_FILE", config_dir / "config.yaml")
    monkeypatch.setattr(config_module, "DEFAULT_RULES_DIR", config_dir / "default-rules")
    monkeypatch.setattr(config_module, "_config_cache", None)
    config_module.save_config(
        {
            "rules_dir": str(rules_dir),
            "offline_versions": {
                "legacy-chip": {
                    "versions": ["legacy-v1", "legacy-v2"],
                    "default": "legacy-v1",
                }
            },
        }
    )

    result = CliRunner().invoke(config_cmd, ["--show"])

    assert result.exit_code == 0, result.output
    assert "legacy-chip: 2 个版本" in result.output
    assert "exclusive/ (2 个)" in result.output
    assert "legacy-v1" in result.output
    assert "legacy-v2" in result.output
    assert "*默认" in result.output


def test_cfg_show_prints_top_level_legacy_offline_versions(monkeypatch, tmp_path):
    config_dir = tmp_path / ".ghealth_tools"
    rules_dir = config_dir / "rules"
    monkeypatch.setattr(config_module, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(config_module, "CONFIG_FILE", config_dir / "config.yaml")
    monkeypatch.setattr(config_module, "DEFAULT_RULES_DIR", config_dir / "default-rules")
    monkeypatch.setattr(config_module, "_config_cache", None)
    config_module.save_config(
        {"rules_dir": str(rules_dir), "offline_versions": ["top-v1", "top-v2"]}
    )

    result = CliRunner().invoke(config_cmd, ["--show"])

    assert result.exit_code == 0, result.output
    assert "2 个版本" in result.output
    assert "top-v1" in result.output
    assert "top-v2" in result.output


def test_cfg_show_skips_invalid_offline_version_category(monkeypatch, tmp_path):
    config_dir = tmp_path / ".ghealth_tools"
    rules_dir = config_dir / "rules"
    monkeypatch.setattr(config_module, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(config_module, "CONFIG_FILE", config_dir / "config.yaml")
    monkeypatch.setattr(config_module, "DEFAULT_RULES_DIR", config_dir / "default-rules")
    monkeypatch.setattr(config_module, "_config_cache", None)
    config_module.save_config(
        {
            "rules_dir": str(rules_dir),
            "offline_versions": {"broken-chip": {"versions": {"exclusive": 123}}},
        }
    )

    result = CliRunner().invoke(config_cmd, ["--show"])

    assert result.exit_code == 0, result.output
    assert "broken-chip: 0 个版本" in result.output


def test_cli_parse_help():
    runner = CliRunner()
    result = runner.invoke(main, ["parse", "--help"])
    assert result.exit_code == 0


def test_cli_convert_help():
    runner = CliRunner()
    result = runner.invoke(main, ["convert", "--help"])
    assert result.exit_code == 0


def test_cli_classify_help():
    runner = CliRunner()
    result = runner.invoke(main, ["classify", "--help"])
    assert result.exit_code == 0
    assert "--dry-run" in result.output
    assert "--min-rows" in result.output
    assert "--min-size" in result.output
    assert "--conflict" in result.output


def test_cli_split_help():
    runner = CliRunner()
    result = runner.invoke(main, ["split", "--help"])

    assert result.exit_code == 0
    assert "--column-direction" in result.output
    assert "increasing" in result.output
    assert "decreasing" in result.output
    assert "--header-row" in result.output
    assert "--data-start-row" in result.output


@pytest.mark.parametrize(
    "extra, expected",
    [
        (["--header-row", "3"], "必须显式指定分割方式"),
        (["--header-row", "3", "--by-column", "ts"], "--column-value"),
        (["--header-row", "3", "--column-value", "0"], "--by-column"),
        (["--header-row", "3", "--by-time", "60"], "--time-column"),
        (
            ["--header-row", "3", "--by-size", "2", "--by-time", "60"],
            "只能选择一种分割方式",
        ),
        (
            ["--header-row", "3", "--by-size", "2", "--by-column", "ts", "--column-value", "0"],
            "只能选择一种分割方式",
        ),
        (
            ["--header-row", "3", "--data-start-row", "2", "--by-size", "2"],
            "--data-start-row",
        ),
    ],
)
def test_cli_split_rejects_invalid_header_combinations(tmp_path, extra, expected):
    result = CliRunner().invoke(
        main,
        ["split", "-i", str(tmp_path / "in.csv"), "-o", str(tmp_path / "out"), *extra],
    )

    assert result.exit_code == 2
    assert expected in result.output


def test_cli_split_passes_header_options_to_request(monkeypatch, tmp_path):
    from health_tools.api import BatchResult

    captured = {}

    def fake_run_split(request, *, context=None):
        captured["request"] = request
        return BatchResult("split")

    monkeypatch.setattr("health_tools.api.run_split", fake_run_split)
    result = CliRunner().invoke(
        main,
        [
            "split",
            "-i",
            str(tmp_path / "in.csv"),
            "-o",
            str(tmp_path / "out"),
            "--header-row",
            "3",
            "--data-start-row",
            "4",
            "--by-column",
            "TimeStamp",
            "--column-value",
            "2",
            "--delimiter",
            ";",
            "--encoding",
            "gb18030",
        ],
    )

    assert result.exit_code == 0, result.output
    request = captured["request"]
    assert request.header_row == 3
    assert request.data_start_row == 4
    assert request.by_column == "TimeStamp"
    assert request.column_value == 2
    assert request.delimiter == ";"
    assert request.encoding == "gb18030"


def test_cli_split_end_to_end_replays_info_lines(tmp_path):
    source = tmp_path / "data.csv"
    source.write_text(
        "# device: GH3220\n# sn: A001\nTimeStamp,red,ir\n1,10,20\n2,11,21\n",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        main,
        [
            "split",
            "-i",
            str(source),
            "-o",
            str(tmp_path / "out"),
            "--header-row",
            "3",
            "--by-size",
            "1",
        ],
    )

    assert result.exit_code == 0, result.output
    outputs = sorted((tmp_path / "out").glob("data_*.csv"))
    assert len(outputs) == 2
    for path in outputs:
        assert path.read_text(encoding="utf-8").splitlines()[:3] == [
            "# device: GH3220",
            "# sn: A001",
            "TimeStamp,red,ir",
        ]


def test_cli_split_rejects_invalid_column_direction(tmp_path):
    result = CliRunner().invoke(
        main,
        [
            "split",
            "-i",
            str(tmp_path / "input.csv"),
            "-o",
            str(tmp_path / "output"),
            "--column-direction",
            "ascending",
        ],
    )

    assert result.exit_code == 2
    assert "Invalid value for '--column-direction'" in result.output


def test_cli_split_passes_column_direction_to_request(monkeypatch, tmp_path):
    from health_tools.api import BatchResult

    captured = {}

    def fake_run_split(request, *, context=None):
        captured["request"] = request
        return BatchResult("split")

    monkeypatch.setattr("health_tools.api.run_split", fake_run_split)
    result = CliRunner().invoke(
        main,
        [
            "split",
            "-i",
            str(tmp_path / "input.csv"),
            "-o",
            str(tmp_path / "output"),
            "--by-column",
            "frame_cnt",
            "--column-direction",
            "decreasing",
        ],
    )

    assert result.exit_code == 0, result.output
    assert captured["request"].column_direction == "decreasing"


@pytest.mark.parametrize("command", ["evaluate", "classify", "offline", "plot", "analyze"])
def test_accuracy_commands_expose_shared_options(command):
    result = CliRunner().invoke(main, [command, "--help"])

    assert result.exit_code == 0
    assert "--accuracy-thresholds" in result.output
    assert "--accuracy-inclusive" in result.output
    assert "--accuracy-strict" in result.output


@click.command()
@accuracy_options
def _accuracy_option_command(accuracy_thresholds, accuracy_inclusive):
    click.echo(f"{accuracy_thresholds}|{accuracy_inclusive}")


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--accuracy-thresholds", "5,10,15"], "(5.0, 10.0, 15.0)|False"),
        (
            ["--accuracy-thresholds", "3.5,6", "--accuracy-inclusive"],
            "(3.5, 6.0)|True",
        ),
    ],
)
def test_accuracy_options_parse_valid_values(args, expected):
    result = CliRunner().invoke(_accuracy_option_command, args)

    assert result.exit_code == 0
    assert result.output.strip() == expected


@pytest.mark.parametrize("value", ["", "5,0", "5,-1", "5,5", "5,nan", "5,inf"])
def test_accuracy_options_reject_invalid_values(value):
    result = CliRunner().invoke(
        _accuracy_option_command,
        ["--accuracy-thresholds", value],
    )

    assert result.exit_code != 0
    assert "Invalid value" in result.output
