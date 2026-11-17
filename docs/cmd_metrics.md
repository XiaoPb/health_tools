# metrics 命令

增强统计分析，提供多种指标组合和过滤器，输出详细 Excel 报表。

## 基本用法

```bash
ghealth_tool metrics --root <数据目录> --profiles <指标组合> --out <输出文件>
```

## 参数

| 参数 | 说明 |
|-----|------|
| `--root` | 数据根目录（必需） |
| `--profiles` | 指标组合，逗号分隔（默认 basic） |
| `--group-by` | 分组列名（默认 version） |
| `--filter-out-by` | 误差过滤阈值 |
| `--filter-snr` | SNR 过滤阈值 |
| `--out` | 输出 Excel 文件（必需） |

## 指标组合

### 内置组合

| 组合名 | 包含指标 | 用途 |
|-------|---------|------|
| `basic` | MAE, RMSE, Within±3 | 基础统计 |
| `accuracy` | MAE, RMSE, Within±3, Within±5, 中位数误差 | 准确度分析 |
| `full` | 所有可用指标 | 完整报告 |

### 内置指标

| 指标名 | 说明 | 计算方式 |
|-------|------|---------|
| `mae` | 平均绝对误差 | `mean(abs(value - ref))` |
| `rmse` | 均方根误差 | `sqrt(mean((value - ref)^2))` |
| `within_3` | ±3 准确度 | `mean(abs(value - ref) <= 3)` |
| `within_5` | ±5 准确度 | `mean(abs(value - ref) <= 5)` |
| `median_error` | 中位数误差 | `median(abs(value - ref))` |
| `p95_error` | 95分位误差 | `quantile(abs(value - ref), 0.95)` |
| `bias` | 偏差（有符号平均误差） | `mean(value - ref)` |

## 过滤器

### out_by - 误差过滤

排除误差超过阈值的样本：

```bash
ghealth_tool metrics --root output/ --profiles accuracy \
  --filter-out-by 15.0 --out filtered_metrics.xlsx
```

### snr - 信噪比过滤

排除 SNR 低于阈值的样本（需要数据包含 `snr` 列）：

```bash
ghealth_tool metrics --root output/ --profiles basic \
  --filter-snr 0.5 --out high_snr_metrics.xlsx
```

### 组合过滤

```bash
ghealth_tool metrics --root output/ --profiles full \
  --filter-out-by 10.0 --filter-snr 0.5 --out strict_metrics.xlsx
```

## 使用场景

### 场景1: 离线跑库后增强统计

```bash
# 1. 离线跑库
ghealth_tool offline -i converted/ -c gh3220 --versions v1,v2,v3

# 2. 基础评估
ghealth_tool evaluate --root offline_output/ --versions v1,v2,v3

# 3. 增强统计
ghealth_tool metrics --root offline_output/ --profiles accuracy \
  --filter-out-by 15.0 --out enhanced_report.xlsx
```

### 场景2: 多口径对比

对同一数据集使用不同过滤条件：

```bash
# 不过滤
ghealth_tool metrics --root output/ --profiles accuracy --out all_samples.xlsx

# 过滤大误差
ghealth_tool metrics --root output/ --profiles accuracy \
  --filter-out-by 10.0 --out filtered_10.xlsx

# 严格过滤
ghealth_tool metrics --root output/ --profiles accuracy \
  --filter-out-by 5.0 --filter-snr 0.5 --out filtered_strict.xlsx
```

### 场景3: 分组分析

```bash
# 按版本分组（默认）
ghealth_tool metrics --root output/ --profiles full --group-by version --out by_version.xlsx

# 按场景分组
ghealth_tool metrics --root output/ --profiles full --group-by scene --out by_scene.xlsx

# 按用户分组
ghealth_tool metrics --root output/ --profiles full --group-by user_id --out by_user.xlsx
```

## 输出格式

Excel 文件包含多个工作表：

### 概览页

```
增强统计报告

生成时间      2025-01-17 15:30:00
数据集        E:\Projects\output
组数          3

组名          样本数
v1           150
v2           148
v3           152
```

### 详细指标页（每个组一个工作表）

```
指标详情

指标名称            值
mae              2.3456
rmse             3.1234
within_3         0.8500
within_5         0.9200
median_error     1.9800
p95_error        6.7800
bias             -0.5600
```

## 数据要求

输入数据必须包含以下列：

- `value`: 测量值
- `ref`: 参考值
- 分组列（默认 `version`）

可选列：

- `snr`: 信噪比（用于 SNR 过滤）

示例数据结构：

```csv
version,scene,value,ref,snr
v1,rest,95,96,0.85
v1,rest,94,96,0.90
v2,walk,92,94,0.65
```

## 与其他命令配合

### 与 evaluate 配合

```bash
# evaluate 生成基础报告
ghealth_tool evaluate --root output/ --versions v1,v2,v3

# metrics 生成增强统计
ghealth_tool metrics --root output/ --profiles full --out enhanced.xlsx
```

### 与 offline 配合

完整流水线：

```bash
# 1. 转换
ghealth_tool convert -i raw/ -o converted/ -c gh3220 -r rule.yaml

# 2. 离线跑库
ghealth_tool offline -i converted/ -c gh3220 --versions v1,v2,v3

# 3. 基础评估
ghealth_tool evaluate --root offline_output/ --versions v1,v2,v3

# 4. 增强统计
ghealth_tool metrics --root offline_output/ --profiles accuracy --out metrics.xlsx
```

## 自定义指标

Python API 支持注册自定义指标：

```python
from health_tools.core.metrics import get_registry

def custom_metric(df):
    """自定义指标"""
    return df["value"].std()

registry = get_registry()
registry.register_metric("std_dev", custom_metric)
registry.register_profile("custom", ["mae", "rmse", "std_dev"])
```

然后在命令行使用：

```bash
python my_analysis.py  # 注册自定义指标
ghealth_tool metrics --root output/ --profiles custom --out custom_metrics.xlsx
```

## 注意事项

1. **数据完整性**：过滤后样本量过小会影响统计意义，报告中包含样本数供参考。

2. **分组列存在性**：`--group-by` 指定的列必须存在，否则报错。

3. **过滤顺序**：多个过滤器是"与"关系，样本必须同时满足所有条件。

4. **性能**：大数据集（>100万样本）计算可能较慢，考虑先采样或分批处理。

## 错误处理

**错误：未找到 merged_results.csv**

```bash
# 检查数据目录结构
ls -R output/
```

metrics 命令查找 `**/merged_results.csv`，确保离线跑库或评估命令已生成此文件。

**错误：Unknown profile: xxx**

使用 `basic`、`accuracy` 或 `full`，自定义组合需通过 Python API 注册。

**错误：Missing column: snr**

使用 `--filter-snr` 时数据必须包含 `snr` 列，检查数据来源或移除此过滤器。

## 参见

- [evaluate 命令](cmd_evaluate.md)
- [offline 命令](cmd_offline.md)
- [Python API](api_usage.md)
