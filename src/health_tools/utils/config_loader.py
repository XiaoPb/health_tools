"""YAML 配置加载器

提供分层配置加载和合并功能。
"""

from pathlib import Path
from typing import Any, Dict, Optional

import yaml


class ConfigError(Exception):
    """配置错误"""

    pass


def load_config(
    default_config: Optional[Path] = None,
    user_config: Optional[Path] = None,
    cli_args: Optional[Any] = None,
) -> Dict[str, Any]:
    """加载并合并配置

    优先级：cli_args > user_config > default_config

    Args:
        default_config: 默认配置文件路径
        user_config: 用户配置文件路径
        cli_args: 命令行参数对象（argparse.Namespace）

    Returns:
        合并后的配置字典
    """
    config: Dict[str, Any] = {}

    # 加载默认配置
    if default_config and default_config.exists():
        with open(default_config) as f:
            config = yaml.safe_load(f) or {}

    # 合并用户配置
    if user_config and user_config.exists():
        with open(user_config) as f:
            user = yaml.safe_load(f) or {}
        config = _deep_merge(config, user)

    # 合并命令行参数
    if cli_args:
        cli_dict = _args_to_dict(cli_args)
        config = _deep_merge(config, cli_dict)

    return config


def _deep_merge(base: Dict, override: Dict) -> Dict:
    """深度合并字典"""
    result = base.copy()
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _args_to_dict(args: Any) -> Dict:
    """转换命令行参数到字典

    仅包含非 None 的值
    """
    if hasattr(args, "__dict__"):
        return {k: v for k, v in vars(args).items() if v is not None}
    return {}


def validate_config(config: Dict, required_keys: list) -> None:
    """验证配置必需字段

    Args:
        config: 配置字典
        required_keys: 必需键列表（支持嵌套，如 "inputs.raw_dir"）

    Raises:
        ConfigError: 缺少必需字段
    """
    for key_path in required_keys:
        keys = key_path.split(".")
        value = config
        for key in keys:
            if not isinstance(value, dict) or key not in value:
                raise ConfigError(f"Missing required config key: {key_path}")
            value = value[key]


def save_config(config: Dict, path: Path) -> None:
    """保存配置到文件

    Args:
        config: 配置字典
        path: 输出路径
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(config, f, allow_unicode=True, default_flow_style=False, indent=2)
