# init-rule 命令

规则辅助生成工具，通过扫描原始数据自动推断列映射，生成规则草稿。

## 基本用法

```bash
# 完整流程
ghealth_tool init-rule scan --raw-dir data/ --out scan.json
ghealth_tool init-rule draft --scan scan.json --chip gh3036 --out draft.yaml
# 编辑 draft.answers.json 回答问题
ghealth_tool init-rule apply --draft draft.yaml --answers draft.answers.json --out rule.yaml
```

## 子命令

### scan - 扫描原始数据

扫描目录中的 CSV 文件，分析列结构和编码。

```bash
ghealth_tool init-rule scan --raw-dir <目录> --out <输出文件>
```

**参数**

| 参数 | 说明 |
|-----|------|
| `--raw-dir` | 原始数据目录（必需） |
| `--out` | 输出扫描结果文件（必需，JSON 格式） |
| `--sample-size` | 采样文件数（默认 5） |

**输出示例**

```json
{
  "files_scanned": 5,
  "columns": [
    {"name": "Time", "frequency": 5},
    {"name": "SpO2", "frequency": 5},
    {"name": "HR", "frequency": 4}
  ],
  "encodings": {
    "file1.csv": "utf-8",
    "file2.csv": "gbk"
  }
}
```

### draft - 生成规则草稿

基于扫描结果生成规则草稿，自动推断常见列角色。

```bash
ghealth_tool init-rule draft --scan <扫描文件> --chip <芯片型号> --out <输出文件>
```

**参数**

| 参数 | 说明 |
|-----|------|
| `--scan` | 扫描结果文件（必需） |
| `--chip` | 芯片型号，如 gh3036、gh3220（必需） |
| `--out` | 输出草稿文件（默认 draft.yaml） |

**自动推断规则**

工具会识别常见列名模式：

- 时间列：包含 `time`、`timestamp`、`秒` 的列
- 血氧列：包含 `spo2`、`血氧` 的列
- 心率列：包含 `hr`、`heartrate`、`心率` 的列
- 参考值列：包含 `ref`、`reference`、`参考` 的列

**问题列表**

未能自动推断的列会生成问题列表，同时创建答案模板文件 `draft.answers.json`：

```json
{
  "UnknownCol1": "ignore",
  "UnknownCol2": "spo2"
}
```

选项：`spo2`、`hr`、`reference`、`ignore`

### apply - 应用用户答案

将用户答案合并到草稿，生成最终规则。

```bash
ghealth_tool init-rule apply --draft <草稿文件> --answers <答案文件> --out <输出文件>
```

**参数**

| 参数 | 说明 |
|-----|------|
| `--draft` | 规则草稿文件（必需） |
| `--answers` | 用户答案文件（必需） |
| `--out` | 输出规则文件（必需） |

## 使用场景

### 场景1: 首次处理陌生 CSV 格式

```bash
# 1. 扫描数据
ghealth_tool init-rule scan --raw-dir raw_data/ --out scan.json

# 2. 生成草稿
ghealth_tool init-rule draft --scan scan.json --chip gh3036 --out draft.yaml

# 3. 查看问题列表
cat draft.yaml  # 查看 questions 部分

# 4. 编辑答案文件
vim draft.answers.json

# 5. 生成最终规则
ghealth_tool init-rule apply --draft draft.yaml --answers draft.answers.json --out my_parse_rule.yaml

# 6. 验证规则
ghealth_tool validate my_parse_rule.yaml

# 7. 使用规则
ghealth_tool parse -i raw_data/ -o parsed/ -r my_parse_rule.yaml
```

### 场景2: 快速原型

如果所有列都能自动推断，跳过答案环节：

```bash
ghealth_tool init-rule scan --raw-dir data/ --out scan.json
ghealth_tool init-rule draft --scan scan.json --chip gh3220 --out auto_rule.yaml
# 直接使用（如果没有 questions）
ghealth_tool parse -i data/ -o parsed/ -r auto_rule.yaml
```

## 生成的规则格式

生成的规则是标准的 `parse` 规则 YAML：

```yaml
meta:
  chip: gh3036
  auto_generated: true

columns:
  - name: Time
    role: time
    unit: s
  - name: SpO2
    role: spo2
  - name: HR
    role: hr
  - name: Reference
    role: reference
```

## 注意事项

1. **采样限制**：默认只扫描前 5 个文件，大目录可能遗漏列。增加 `--sample-size` 提高覆盖率。

2. **编码检测**：工具会自动检测 CSV 编码，但混合编码目录可能需要手动处理。

3. **正则表达式**：生成的规则只包含列映射，不含数据提取正则。如需解析非标准格式日志，需手动添加 `pattern` 字段。

4. **后续调整**：生成的规则是起点，根据实际数据验证后可能需要调整列类型、单位或计算逻辑。

## 与其他命令配合

### 与 convert 配合

```bash
# 生成 parse 规则
ghealth_tool init-rule scan --raw-dir data/ --out scan.json
ghealth_tool init-rule draft --scan scan.json --chip gh3036 --out parse_rule.yaml

# 解析后再转换
ghealth_tool parse -i data/ -o parsed/ -r parse_rule.yaml
ghealth_tool convert -i parsed/ -o converted/ -c gh3036
```

### 批量处理

```bash
# 多个数据源
for dir in data1 data2 data3; do
  ghealth_tool init-rule scan --raw-dir $dir --out ${dir}_scan.json
  ghealth_tool init-rule draft --scan ${dir}_scan.json --chip gh3036 --out ${dir}_rule.yaml
done
```

## 错误处理

**错误：No CSV files found**

```bash
# 检查目录路径和文件扩展名
ls -la data/
```

**错误：未能推断列角色**

所有未知列都会进入问题列表，必须手动指定。如果列确实无用，答案中填 `ignore`。

**警告：编码不一致**

扫描结果中 `encodings` 显示多种编码，可能导致解析错误。建议统一编码后重新扫描。

## 参见

- [parse 命令](cmd_parse.md)
- [规则文件格式](rules.md)
- [validate 命令](cmd_validate.md)
