"""增强统计引擎 - 注册表"""

from typing import Callable, Dict, List

from .filters import FilterFunc


class MetricRegistry:
    """指标注册表"""

    def __init__(self):
        self._metrics: Dict[str, Callable] = {}
        self._profiles: Dict[str, List[str]] = {}

    def register_metric(self, name: str, func: Callable) -> None:
        """注册指标计算函数

        Args:
            name: 指标名称
            func: 计算函数，签名为 func(df: pd.DataFrame) -> float
        """
        self._metrics[name] = func

    def register_profile(self, name: str, metrics: List[str]) -> None:
        """注册指标组合

        Args:
            name: 组合名称
            metrics: 指标列表
        """
        self._profiles[name] = metrics

    def get_metric(self, name: str) -> Callable:
        """获取指标函数"""
        if name not in self._metrics:
            raise ValueError(f"Unknown metric: {name}")
        return self._metrics[name]

    def get_profile(self, name: str) -> List[str]:
        """获取指标组合"""
        if name not in self._profiles:
            raise ValueError(f"Unknown profile: {name}")
        return self._profiles[name]

    def list_metrics(self) -> List[str]:
        """列出所有指标"""
        return list(self._metrics.keys())

    def list_profiles(self) -> List[str]:
        """列出所有组合"""
        return list(self._profiles.keys())


# 全局注册表
_registry = MetricRegistry()


def get_registry() -> MetricRegistry:
    """获取全局注册表"""
    return _registry
