"""HRV Markdown 摘要报告。"""

from __future__ import annotations

from pathlib import Path

from .models import HrvSummary


def write_hrv_markdown(summary: HrvSummary, output: Path, *, segment_beats: int = 50) -> Path:
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# PPI/HRV 分段对齐分析报告",
        "",
        f"- 记录数：{summary.total}",
        f"- 输入：{summary.source or '-'}",
        f"- 总体结论：{'达标' if summary.overall_pass else '未达标'}",
        "",
        "## 达标标准",
        "",
        "| 标准 | 通过文件数 | 通过率 | 要求 | 结果 |",
        "|---|---:|---:|---:|---|",
    ]
    for row in summary.criterion_rows():
        lines.append(
            f"| {row['label']} | {row['passed']}/{row['total']} | "
            f"{row['ratio'] * 100:.0f}% | {row['pass_ratio'] * 100:.0f}% | "
            f"{'PASS' if row['overall_pass'] else 'FAIL'} |"
        )
    lines.extend(
        [
            "",
            "## 逐文件结果",
            "",
            "| 文件 | 分类 | 对齐拍数 | 剔除点数 | MAE(ms) | RMSSD_dev | RMSSD_polar | "
            "|RMSSD差|(ms) | 达标项 | 综合 |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
    )
    for record in summary.records:
        passed = sum(1 for value in record.criterion_pass.values() if value)
        lines.append(
            f"| {record.name} | {record.category} | {record.n} | {record.n_art} | "
            f"{record.mae1:.2f} | {record.rmd1:.2f} | {record.rmp1:.2f} | "
            f"{record.dR1:.2f} | {passed}/{len(record.criterion_pass)} | "
            f"{'PASS' if record.overall_pass else 'FAIL'} |"
        )
    lines.extend(
        [
            "",
            "## 方法与口径",
            "",
            f"- 分段对齐：Device/Polar 各自 interpolate 清洗后，按 {segment_beats} 拍/段搜索局部 lag，"
            "跨段用连续性惩罚平滑，并裁剪首尾不可对齐段。",
            "- 伪影剔除：对齐后 |device-polar| 超阈值的配对视为不一致拍，两侧同步删除。",
            "- 指标：MAE = 平均绝对误差；RMSSD = 相邻 RR 差值的均方根；"
            "|RMSSD差| = |RMSSD_device - RMSSD_polar|。",
            "- 达标判定按文件口径统计，通过率为满足阈值的文件数占总文件数比例。",
        ]
    )
    if summary.skipped:
        lines.extend(["", "## 跳过记录", ""])
        for item in summary.skipped:
            lines.append(f"- {item.get('name', '')}：{item.get('reason', '')}")
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output
