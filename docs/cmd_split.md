# split 命令

按列值、行数或时间分割 CSV 数据文件。

## 用法

```bash
ghealth_tool split -i <input> -o <output_dir> [options]
```

## 参数

| 参数 | 说明 |
|------|------|
| `-i/--input` | 输入文件或目录 |
| `-o/--output` | 输出目录 |
| `-c/--chip` | 芯片类型 |
| `--by-column` | 按列值分割（如 FRAME_ID） |
| `--column-value` | 分割阈值（默认: 0） |
| `--column-direction` | 可选列方向：`increasing` 或 `decreasing`；出现反向变化时开始新段 |
| `--by-size` | 按行数分割 |
| `--by-time` | 按时间分割（秒） |
| `--time-column` | 时间列名 |
| `--filter` | 目录模式下仅处理文件名包含指定字符的 CSV |
| `-v/--verbose` | 详细输出 |

## 分割模式

| 模式 | 说明 |
|------|------|
| `--by-column` | 当列值等于 `--column-value`，或配置方向后出现反向变化时分割 |
| `--by-size` | 每 N 行分割为一个文件 |
| `--by-time` | 按时间列每 N 秒分割 |

## 输出与异常汇总

- 输入为目录时递归处理 CSV，并使用进度条显示进度。
- 默认输出“分割结果”汇总，成功文件不逐条打印。
- 空文件、格式错误和列缺失会统计到原因表并标记为跳过，读取失败等异常标记为失败；单个不符合格式的 CSV 不会中断整个目录处理。
- 使用 `-v/--verbose` 时显示失败/跳过文件明细。

## 示例

```bash
# 按 FRAME_ID 分割
ghealth_tool split -i data.csv -o ./split/ --chip gh3036 --by-column FRAME_ID -v

# frame_cnt 预期递增：值为 0 或从 500 回跳到 10 时开始新段
ghealth_tool split -i data.csv -o ./split/ \
  --by-column frame_cnt --column-value 0 --column-direction increasing

# frame_cnt 预期递减：值为 0 或当前值大于前值时开始新段
ghealth_tool split -i data.csv -o ./split/ \
  --by-column frame_cnt --column-value 0 --column-direction decreasing

# 按行数分割
ghealth_tool split -i data.csv -o ./split/ --by-size 1000 -v

# 按时间分割（每 60 秒）
ghealth_tool split -i data.csv -o ./split/ --by-time 60 --time-column TimeStamp -v
```
