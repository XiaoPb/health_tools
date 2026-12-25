"""HRV 图表生成。

迁移自 ``scripts/utils/charts.py``：分段对齐诊断图、剔除前后对比图和按文件
达标柱状图。所有图都会先配置中文字体。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional, Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager

from health_tools.models.rules import HrvCriterionRule

from .alignment import rmssd
from .models import HrvRecord

_FONT_SET = False


def setup_cjk_font() -> None:
    """配置可用的中文字体（幂等）。"""
    global _FONT_SET
    if _FONT_SET:
        return
    for family in [
        "Microsoft YaHei",
        "SimHei",
        "Noto Sans CJK SC",
        "WenQuanYi Micro Hei",
        "Source Han Sans SC",
        "PingFang SC",
    ]:
        if any(font.name == family for font in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = family
            break
    plt.rcParams["axes.unicode_minus"] = False
    _FONT_SET = True


def _headroom(axis, *series: np.ndarray, extra: float = 0.22) -> None:
    if not series:
        return
    upper = max(float(np.nanmax(item)) for item in series if len(item))
    lower = min(float(np.nanmin(item)) for item in series if len(item))
    span = upper - lower or 1.0
    axis.set_ylim(lower - 0.04 * span, upper + extra * span)


def plot_series_compare(
    axis,
    device: Sequence[float],
    polar: Sequence[float],
    *,
    seg_meta: Optional[Sequence[Any]] = None,
    seg_metrics: Optional[Sequence[Any]] = None,
    mask: Optional[np.ndarray] = None,
    kinds: Optional[Sequence[str]] = None,
    mark_removals: bool = False,
) -> None:
    """在 axis 上绘制 Device/Polar 对比曲线。"""
    length = min(len(device), len(polar))
    device_array = np.asarray(device[:length], dtype=float)
    polar_array = np.asarray(polar[:length], dtype=float)
    x = np.arange(length)
    axis.plot(x, device_array, lw=0.9, color="#1f77b4", label="Device")
    axis.plot(x, polar_array, lw=0.9, alpha=0.85, color="#ff7f0e", label="Polar")
    _headroom(axis, device_array, polar_array)
    if seg_meta:
        for start, end, lag, length_value in seg_meta:
            if 0 < start < length:
                axis.axvline(start, color="gray", lw=0.7, ls="--", alpha=0.6)
        if seg_metrics:
            for index, (start, end, lag, length_value) in enumerate(seg_meta):
                mean_error, delta = seg_metrics[index]
                axis.annotate(
                    f"{mean_error:.0f}/{delta:.0f}",
                    ((start + end) / 2, float(np.nanmax(device_array)) * 1.02),
                    ha="center",
                    va="bottom",
                    fontsize=7,
                    color="#555555",
                )
    if mark_removals and mask is not None:
        for index in np.where(mask)[0]:
            axis.axvspan(index - 0.4, index + 0.4, color="red", alpha=0.18)
            if kinds:
                axis.annotate(
                    kinds[index],
                    (index, float(max(np.nanmax(device_array), np.nanmax(polar_array))) * 1.03),
                    ha="center",
                    fontsize=6,
                    color="red",
                    rotation=45,
                )
    axis.set_xlabel("对齐后拍序")
    axis.set_ylabel("RRI / PPI (ms)")
    axis.grid(True, alpha=0.2)
    axis.legend(loc="upper right")


def _info_box(axis, lines: Sequence[str]) -> None:
    axis.text(
        0.01,
        0.98,
        "\n".join(lines),
        transform=axis.transAxes,
        va="top",
        ha="left",
        fontsize=8,
        bbox=dict(boxstyle="round", facecolor="white", alpha=0.85, edgecolor="0.7"),
    )


def plot_aligned_result(
    record: HrvRecord,
    out_dir: Path,
    *,
    marked: bool = True,
    clean: bool = True,
    fmt: str = "png",
    dpi: int = 170,
) -> List[Path]:
    """生成剔除后无标注图和剔除诊断图。"""
    setup_cjk_font()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: List[Path] = []

    if clean:
        figure, axis = plt.subplots(1, 1, figsize=(15, 5.2))
        plot_series_compare(axis, record.final_device, record.final_polar)
        axis.set_title(
            f"{record.name}  剔除后最终结果  |  |RMSSD差| {record.dR1:.2f} ms "
            f"| MAE {record.mae1:.2f} ms",
            fontsize=11,
        )
        _info_box(
            axis,
            [
                f"RMSSD(dev/pol): {record.rmd1:.2f}/{record.rmp1:.2f}",
                f"|RMSSD差|: {record.dR1:.2f} ms",
                f"MAE: {record.mae1:.2f} ms",
            ],
        )
        figure.tight_layout()
        path = out_dir / f"{record.name}_after_artifact_removal_noMark.{fmt}"
        figure.savefig(path, dpi=dpi, bbox_inches="tight")
        plt.close(figure)
        paths.append(path)
        record.figure = str(path)

    if marked:
        figure, axis = plt.subplots(1, 1, figsize=(15, 5.2))
        plot_series_compare(
            axis,
            record.aligned_device,
            record.aligned_polar,
            mask=record.mask,
            kinds=record.kinds,
            mark_removals=True,
        )
        axis.set_title(
            f"{record.name}  剔除真伪影({record.n_art}点)  |  "
            f"|RMSSD差| {record.dR0:.2f}→{record.dR1:.2f} ms  |  "
            f"MAE {record.mae0:.2f}→{record.mae1:.2f}",
            fontsize=11,
        )
        _info_box(
            axis,
            [
                f"RMSSD(dev/pol) 剔前: {record.rmd0:.2f}/{record.rmp0:.2f}",
                f"RMSSD(dev/pol) 剔后: {record.rmd1:.2f}/{record.rmp1:.2f}",
                f"|RMSSD差|: {record.dR0:.2f} → {record.dR1:.2f} ms",
                f"MAE: {record.mae0:.2f} → {record.mae1:.2f} ms",
                f"真伪影点: {record.n_art} 个",
            ],
        )
        figure.tight_layout()
        path = out_dir / f"{record.name}_after_artifact_removal.{fmt}"
        figure.savefig(path, dpi=dpi, bbox_inches="tight")
        plt.close(figure)
        paths.append(path)
        record.marked_figure = str(path)
    return paths


def plot_segmented_alignment(
    record: HrvRecord,
    out_dir: Path,
    *,
    segment_beats: int = 50,
    fmt: str = "png",
    dpi: int = 170,
) -> Optional[Path]:
    """绘制分段对齐结果与逐段诊断标注。"""
    setup_cjk_font()
    result = record.align or {}
    device = result.get("device_aligned")
    polar = result.get("polar_aligned")
    if device is None or polar is None or len(device) == 0 or len(polar) == 0:
        return None
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    length = min(len(device), len(polar))
    device = device[:length]
    polar = polar[:length]
    mae = float(np.mean(np.abs(device - polar)))
    rmd = rmssd(device)
    rmp = rmssd(polar)
    delta = abs(rmd - rmp)

    figure, axis = plt.subplots(1, 1, figsize=(15, 5.2))
    plot_series_compare(
        axis,
        device,
        polar,
        seg_meta=result.get("seg_meta"),
        seg_metrics=[(row["mae_c"], row["abs_dR"]) for row in result.get("segs", [])],
    )
    current = axis.get_ylim()
    axis.set_ylim(current[0], current[1] + 0.06 * (current[1] - current[0]))
    mode = "预对齐" if record.trace.get("prealigned") else "分段对齐"
    axis.set_title(
        f"{record.name}  {mode}(段长{segment_beats}拍)  |  整组 MAE={mae:.2f}ms"
        f" | RMSSD dev/pol={rmd:.2f}/{rmp:.2f} | |RMSSD差|={delta:.2f}ms",
        fontsize=11,
    )
    _info_box(
        axis,
        [
            f"整组 MAE: {mae:.2f} ms",
            f"RMSSD(device)={rmd:.2f} / RMSSD(polar)={rmp:.2f}",
            f"|RMSSD差|={delta:.2f} ms",
            f"对齐拍数: {length} | 段数: {len(result.get('segs', []))} "
            f"| 裁剪: {result.get('trimmed', 0)}",
            "段内数字=MAE/|dR| (仅诊断)",
        ],
    )
    figure.tight_layout()
    path = out_dir / f"{record.name}_segmented_alignment.{fmt}"
    figure.savefig(path, dpi=dpi, bbox_inches="tight")
    plt.close(figure)
    record.alignment_figure = str(path)
    return path


def plot_aggregate_bars(
    records: Sequence[HrvRecord],
    out_path: Path,
    criteria: Sequence[HrvCriterionRule],
    *,
    segment_beats: int = 50,
    fmt: str = "png",
    dpi: int = 170,
) -> Path:
    """按文件绘制 MAE 与 |RMSSD差| 达标柱状图。"""
    setup_cjk_font()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    names = [record.name for record in records]
    mae_values = [record.mae1 for record in records]
    delta_values = [record.dR1 for record in records]
    indices = np.arange(len(names))
    mae_threshold = next(
        (criterion.threshold for criterion in criteria if criterion.metric == "mae"), 15.0
    )
    delta_thresholds = [
        criterion.threshold for criterion in criteria if criterion.metric == "abs_rmssd_diff"
    ] or [6.0, 3.0]

    figure, axes = plt.subplots(1, 2, figsize=(14, 4.8))
    colors = ["#1f77b4" if value < mae_threshold else "#d62728" for value in mae_values]
    axes[0].bar(indices, mae_values, color=colors)
    axes[0].axhline(mae_threshold, color="red", lw=2, ls="--", label=f"阈值 {mae_threshold:g}ms")
    axes[0].set_xticks(indices)
    axes[0].set_xticklabels(names, rotation=30, ha="right", fontsize=8)
    axes[0].set_ylabel("MAE (ms)")
    axes[0].set_title(
        f"按文件 MAE（S={segment_beats}）  "
        f"达标 {sum(1 for value in mae_values if value < mae_threshold)}/{max(len(names), 1)}"
    )
    axes[0].legend()
    axes[0].grid(alpha=0.2, axis="y")
    for index, value in enumerate(mae_values):
        axes[0].text(index, value + 0.2, f"{value:.1f}", ha="center", fontsize=8)

    delta_colors = [
        "#2ca02c" if all(value <= threshold for threshold in delta_thresholds) else "#d62728"
        for value in delta_values
    ]
    axes[1].bar(indices, delta_values, color=delta_colors)
    for threshold in delta_thresholds:
        axes[1].axhline(threshold, lw=2, ls="--", label=f"阈值 {threshold:g}ms")
    axes[1].set_xticks(indices)
    axes[1].set_xticklabels(names, rotation=30, ha="right", fontsize=8)
    axes[1].set_ylabel("|RMSSD差| (ms)")
    axes[1].set_title(
        f"按文件 |RMSSD差|（S={segment_beats}）  "
        f"≤{delta_thresholds[0]:g}:{sum(1 for value in delta_values if value <= delta_thresholds[0])}/{max(len(names), 1)}"
    )
    axes[1].legend()
    axes[1].grid(alpha=0.2, axis="y")
    for index, value in enumerate(delta_values):
        axes[1].text(index, value + 0.1, f"{value:.1f}", ha="center", fontsize=8)
    figure.tight_layout()
    figure.savefig(out_path, dpi=dpi, bbox_inches="tight")
    plt.close(figure)
    return out_path
