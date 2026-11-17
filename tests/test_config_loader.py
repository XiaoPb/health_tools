"""测试 YAML 配置加载器"""

from argparse import Namespace
from pathlib import Path

import pytest

from health_tools.utils.config_loader import (
    ConfigError,
    load_config,
    save_config,
    validate_config,
)


@pytest.fixture
def default_config(tmp_path):
    """创建默认配置文件"""
    config_path = tmp_path / "default.yaml"
    config_path.write_text(
        """
project:
  name: "Default Project"
  chip: gh3036

inputs:
  raw_dir: "/default/raw"
  rule_file: "/default/rule.yaml"

outputs:
  root: "./default_output"

selection:
  strategy: first_after
  parameters:
    after_seconds: 10.0
"""
    )
    return config_path


@pytest.fixture
def user_config(tmp_path):
    """创建用户配置文件"""
    config_path = tmp_path / "user.yaml"
    config_path.write_text(
        """
project:
  name: "User Project"

inputs:
  raw_dir: "/user/raw"

selection:
  parameters:
    after_seconds: 20.0
"""
    )
    return config_path


def test_load_default_config_only(default_config):
    """测试只加载默认配置"""
    config = load_config(default_config=default_config)

    assert config["project"]["name"] == "Default Project"
    assert config["project"]["chip"] == "gh3036"
    assert config["inputs"]["raw_dir"] == "/default/raw"
    assert config["selection"]["strategy"] == "first_after"


def test_merge_user_config(default_config, user_config):
    """测试合并用户配置"""
    config = load_config(default_config=default_config, user_config=user_config)

    # 用户配置覆盖默认配置
    assert config["project"]["name"] == "User Project"
    assert config["inputs"]["raw_dir"] == "/user/raw"

    # 未覆盖的保留默认值
    assert config["project"]["chip"] == "gh3036"
    assert config["inputs"]["rule_file"] == "/default/rule.yaml"

    # 嵌套字典深度合并
    assert config["selection"]["strategy"] == "first_after"
    assert config["selection"]["parameters"]["after_seconds"] == 20.0


def test_cli_args_override(default_config, user_config):
    """测试命令行参数覆盖"""
    cli_args = Namespace(
        inputs={"raw_dir": "/cli/raw"},
        outputs={"root": "/cli/output"},
    )

    config = load_config(
        default_config=default_config, user_config=user_config, cli_args=cli_args
    )

    # CLI 优先级最高
    assert config["inputs"]["raw_dir"] == "/cli/raw"
    assert config["outputs"]["root"] == "/cli/output"

    # 其他值保持用户或默认配置
    assert config["project"]["name"] == "User Project"
    assert config["project"]["chip"] == "gh3036"


def test_validate_config_success(default_config):
    """测试配置验证成功"""
    config = load_config(default_config=default_config)

    # 验证必需字段
    validate_config(
        config, ["project.name", "project.chip", "inputs.raw_dir", "outputs.root"]
    )


def test_validate_config_missing_key(default_config):
    """测试配置验证失败"""
    config = load_config(default_config=default_config)

    with pytest.raises(ConfigError, match="Missing required config key: nonexistent"):
        validate_config(config, ["nonexistent"])


def test_validate_nested_missing_key(default_config):
    """测试嵌套键验证失败"""
    config = load_config(default_config=default_config)

    with pytest.raises(ConfigError, match="Missing required config key: inputs.nonexistent"):
        validate_config(config, ["inputs.nonexistent"])


def test_save_config(tmp_path):
    """测试保存配置"""
    config = {"project": {"name": "Test", "chip": "gh3220"}, "inputs": {"raw_dir": "/test"}}

    output_path = tmp_path / "saved.yaml"
    save_config(config, output_path)

    assert output_path.exists()

    # 重新加载验证
    loaded = load_config(default_config=output_path)
    assert loaded["project"]["name"] == "Test"
    assert loaded["project"]["chip"] == "gh3220"


def test_load_nonexistent_config():
    """测试加载不存在的配置文件"""
    config = load_config(default_config=Path("/nonexistent/config.yaml"))

    # 不存在的文件返回空字典
    assert config == {}


def test_empty_cli_args(default_config):
    """测试空的 CLI 参数"""
    cli_args = Namespace()

    config = load_config(default_config=default_config, cli_args=cli_args)

    # 应该只有默认配置
    assert config["project"]["name"] == "Default Project"


def test_cli_args_with_none_values(default_config):
    """测试包含 None 值的 CLI 参数"""
    cli_args = Namespace(
        inputs={"raw_dir": "/cli/raw"},
        outputs=None,  # None 值应被忽略
        extra=None,
    )

    config = load_config(default_config=default_config, cli_args=cli_args)

    assert config["inputs"]["raw_dir"] == "/cli/raw"
    assert config["outputs"]["root"] == "./default_output"
    assert "extra" not in config


def test_priority_order(tmp_path):
    """测试优先级顺序"""
    # 默认配置
    default = tmp_path / "default.yaml"
    default.write_text("value: default\n")

    # 用户配置
    user = tmp_path / "user.yaml"
    user.write_text("value: user\n")

    # CLI 参数
    cli_args = Namespace(value="cli")

    config = load_config(default_config=default, user_config=user, cli_args=cli_args)

    # CLI > 用户 > 默认
    assert config["value"] == "cli"

    # 没有 CLI 参数
    config = load_config(default_config=default, user_config=user)
    assert config["value"] == "user"

    # 只有默认配置
    config = load_config(default_config=default)
    assert config["value"] == "default"
