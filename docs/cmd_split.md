# split 命令

按列值、行数或时间分割 CSV 数据文件。支持任意结构的 CSV：可指定表头行，表头之上的
所有行会作为信息区原样保存，并回填到每个输出文件头部。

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
| `--header-row` | 表头所在行号（从 1 开始）。给出时其上方所有行作为信息区原样回填；不给出时沿用芯片规则 |
| `--data-start-row` | 数据起始行号（从 1 开始），默认取表头下一行；必须大于表头行 |
| `--by-column` | 按列值分割（如 FRAME_ID）；不使用 `--header-row` 时默认 FRAME_ID |
| `--column-value` | 分割阈值；不使用 `--header-row` 时默认 0 |
| `--column-direction` | 可选列方向：`increasing` 或 `decreasing`；出现反向变化时开始新段 |
| `--by-size` | 按行数分割 |
| `--by-time` | 按时间分割（秒） |
| `--time-column` | 时间列名 |
| `--delimiter` | 分隔符；默认沿用芯片规则或逗号 |
| `--encoding` | 输入编码；默认自动探测 |
| `--filter` | 目录模式下仅处理文件名包含指定字符的 CSV |
| `-v/--verbose` | 详细输出 |

## 分割模式

| 模式 | 说明 |
|------|------|
| `--by-column` | 当列值等于 `--column-value`，或配置方向后出现反向变化时分割 |
| `--by-size` | 每 N 行分割为一个文件 |
| `--by-time` | 按时间列每 N 秒分割 |

三种模式互斥，同时给出会直接报错。

## 信息区与表头行

CSV 的行号均从 1 开始。以如下文件为例：

```
# device: GH3220     <- 第 1 行，信息区
# sn: A001           <- 第 2 行，信息区
TimeStamp,red,ir     <- 第 3 行，表头
1,10,20              <- 第 4 行起，数据
```

- 指定 `--header-row 3` 时，前两行作为信息区保存，数据默认从第 4 行开始。
- 分割后每个输出文件都会**原样写回**信息区两行，再加表头和该段数据。
- `--header-row 1` 表示没有信息区，行为与不指定时一致。
- 表头行超出文件行数时报 `格式不对`；表头之后没有数据行时报 `文件为空`。

### 使用 `--header-row` 时必须显式指定分割方式

指定 `--header-row` 后**不会**使用任何隐式默认值，必须明确写出分割方式和分割值：

| 组合 | 结果 |
|------|------|
| `--header-row 3 --by-size 2` | 合法 |
| `--header-row 3 --by-time 60 --time-column TimeStamp` | 合法 |
| `--header-row 3 --by-column TimeStamp --column-value 2` | 合法 |
| `--header-row 3 --by-column TimeStamp`（缺分割值） | 报错 |
| `--header-row 3 --column-value 2`（缺列名） | 报错 |
| `--header-row 3 --by-time 60`（缺时间列） | 报错 |
| `--header-row 3`（没有任何分割方式） | 报错 |

### 与芯片规则的等价关系

`--header-row N` 等价于芯片规则中的 `header_row: N`，数据默认取 `data_start_row: N+1`。
以 GH3220 为例：

```yaml
csv:
  info_row: 1
  header_row: 2
  data_start_row: 3
```

以下两条命令输出逐字节相同：

```bash
ghealth_tool split -i gh3220.csv -o ./out --chip gh3220 --by-column FRAME_ID --column-value 0
ghealth_tool split -i gh3220.csv -o ./out --header-row 2 --by-column FRAME_ID --column-value 0
```

注意：第二条必须显式写出 `--column-value 0`，`--header-row` 场景下不会自动套用默认值 0。

## 输出与异常汇总

- 输入为目录时递归处理 CSV，并使用进度条显示进度；每个文件按各自的 `--header-row` 独立解析信息区。
- 默认输出“分割结果”汇总，成功文件不逐条打印。
- 空文件、格式错误和列缺失会统计到原因表并标记为跳过，读取失败等异常标记为失败；单个不符合格式的 CSV 不会中断整个目录处理。
- 使用 `-v/--verbose` 时显示失败/跳过文件明细。

## 示例

```bash
# 按 FRAME_ID 分割
ghealth_tool split -i data.csv -o ./split/ --chip gh3036 --by-column FRAME_ID -v

# 任意 CSV：表头在第 3 行，前两行作为信息区回填
ghealth_tool split -i data.csv -o ./split/ --header-row 3 --by-size 1000

# 任意 CSV：表头在第 3 行，按自带列 TimeStamp 的值分割
ghealth_tool split -i data.csv -o ./split/ \
  --header-row 3 --by-column TimeStamp --column-value 2

# 分号分隔的 GB18030 文件
ghealth_tool split -i data.csv -o ./split/ \
  --header-row 2 --by-size 500 --delimiter ";" --encoding gb18030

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
