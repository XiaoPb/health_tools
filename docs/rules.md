# 规则文件格式

GHealth Tools 使用 YAML 描述 CSV、日志解析、转换、分类、检查、评估和分析行为。规则把设备差异和
项目配置从 Python 代码中分离出来，便于复用和审查。

## 规则目录与查找顺序

内置规则随 Python 包安装：

```text
src/health_tools/rules/
├── chip/      # gh3036.yaml、gh3036_evk.yaml、gh3220.yaml
├── parse/     # default.yaml、gh3220.yaml
├── classify/  # default.yaml、posture_patterns.yaml、spo2_posture.yaml
├── convert/   # standard.yaml、template.yaml
├── check/     # default.yaml
├── evaluate/  # evaluate_hr.yaml、evaluate_spo2.yaml
└── analysis/  # analysis_hr.yaml、analysis_spo2.yaml、analysis_hrv.yaml
```

运行 `ghealth_tool config --init` 后，可在 `~/.ghealth_tools/rules/` 中放置同样的目录。相对规则名按 **用户目录 → 内置目录** 顺序解析，用户规则可覆盖同名内置规则；绝对路径直接使用。

各命令引用规则的方式：

| 命令 | 选项 | 说明 |
|---|---|---|
| `parse` | `-r/--rule` | parse 规则文件名或路径 |
| `convert` | `-r/--rule` | convert 规则；`--init-rule` 可生成模板 |
| `classify` | `-r/--rule` | classify 规则；`--extend` 追加 patterns |
| `evaluate` | `--rule` | evaluate 规则，默认随 `--type` 选内置 |
| `analyze` | `--rule` | analysis 规则；`--type other` 时必填 |
| `check` | `-r/--rule` | check 规则；可同时用 `-c/--chip` 覆盖规则中的芯片 |
| `check`/`factory`/`offline` | `-c/--chip` | 通过 `chip/<chip>.yaml` 加载芯片规则 |

## 通用约定

- YAML 使用 UTF-8 编码。
- 行号从 1 开始；`info_row: 0` 表示没有信息行。
- 列范围统一使用 `{start-end}` 花括号语法：`CH{0-3}` → `CH0`、`CH1`、`CH2`、`CH3`。多个花括号从左到右嵌套展开，例如 `ALGO{0-1}_CH{0-2}` → `ALGO0_CH0`、`ALGO0_CH1`、`ALGO0_CH2`、`ALGO1_CH0`、…。
- `[]` 是字面量，不参与展开：`rawdata[{0-1}]` 只展开花括号，得到字面列名 `rawdata[0]`、`rawdata[1]`；`acc[0]`、`CH16-31` 这类不含花括号的名称原样保留。**注意** `CH16-31` 是一个名为 “CH16-31” 的列，不是 16~31 的范围；要表示范围请写 `CH{16-31}`。
- 修改规则后先运行 `validate`（适用时），再用一个小文件执行目标命令。

## chip 规则

路径：`rules/chip/<chip>.yaml`。chip 规则定义标准 CSV 的读取方式、完整列顺序，以及检查、产测、离线算法和评估所需的芯片信息。`check`/`factory`/`offline` 通过 `-c/--chip` 加载，`evaluate`/`analyze` 通过 `--chip` 加载；`parse`/`convert` 通过 `target_chip` 间接引用。

```yaml
version: "1.0"
chip: gh3220

csv:
  info_row: 1                 # 信息所在行，0 表示无
  header_row: 2               # 列名所在行
  data_start_row: 3           # 数据开始行
  delimiter: ","              # 分隔符
  encoding: utf-8             # 编码
  info: "Version: GH3220"     # 可选，写入输出 CSV 信息行的固定文本

columns:                       # 完整列顺序（支持 {start-end} 展开）
  - TimeStamp
  - FRAME_ID
  - ACCX
  - ACCY
  - ACCZ
  - CH{0-15}

frame_column: FRAME_ID        # 帧号列；未配置时检查器尝试自动识别
rri:                           # 可选；HRV 芯片帧流布局
  header_row: 1
  data_start_row: 2
  columns: ["rri[0]", "rri[1]", "rri[2]", "rri[3]"]
  valid_column: rri_valid_num
  frame_column: frame_cnt
  sample_rate: 25
acc_columns:                   # X/Y/Z 三轴列；未配置时检查器尝试自动识别
  x: ACCX
  y: ACCY
  z: ACCZ

check_columns:                 # 检查专用列组
  data: [CH{0-15}]             # 原始数据列，覆盖基于列名的自动识别
  agc: [AGC_INFO_CH{0-15}]     # AGC 列，供 check 解析位段

factory_columns: [CH{0-15}]    # 参与 SNR/CTR/Noise 计算的列（自动过滤全零列）

factory_config:                # 采样率与三个产测指标的截取时长
  sample_rate: 100
  snr:  {skip_head_seconds: 10, skip_tail_seconds: 10, min_duration_seconds: 90}
  ctr:  {skip_head_seconds: 1,  skip_tail_seconds: 0,  min_duration_seconds: 2}
  noise: {skip_head_seconds: 2, skip_tail_seconds: 0,  min_duration_seconds: 4}

chip_info:                     # ADC 与物理量解析参数，见下文
  adc_full_scale: 8388608
  adc_offset: 8388608
  adc_vref: 1.8
  tia_ratio: 2
  gain:
    source: "AGC_INFO_CH{0-15}"
    bits: "[3:0]"
    type: "int"
    unit: ""
    desc: "增益等级"

gain_tia_map:                  # 增益等级到 TIA 电阻的映射，见下文
  unit: "KΩ"
  map:
    0: 10
    1: 25

hr_ref_column:                 # 心率参考列（列名: 1-based 列索引）
  REF_RESULT0: 30
spo_ref_column:                # 血氧参考列（列名: 1-based 列索引）
  REF_RESULT5: 35
```

### 字段说明

| 字段 | 类型 | 说明 |
|---|---|---|
| `version` | string | 规则版本 |
| `chip` | string | 芯片标识，`-c/--chip` 即取此名 |
| `csv` | object | CSV 行号、分隔符、编码与可选 `info` 文本 |
| `csv.info_row` | int | 信息所在行，`0` 表示无信息行 |
| `csv.header_row` | int | 列名所在行 |
| `csv.data_start_row` | int | 数据开始行 |
| `csv.delimiter` | string | 字段分隔符 |
| `csv.encoding` | string | 文件编码 |
| `csv.info` | string | 可选；写入输出 CSV 信息行的固定文本 |
| `columns` | list | 完整列顺序；转换输出、离线预检和 parse 的 `target_chip` 输出都按此顺序 |
| `frame_column` | string | 帧号列；未配置时 `check` 尝试自动识别 |
| `rri` | object | 可选；HRV 芯片帧流布局：`header_row`、`data_start_row`、`delimiter`、`columns`、`valid_column`、`frame_column`、`sample_rate` |
| `acc_columns` | object | `x`/`y`/`z` 三轴列；未配置时 `check` 尝试自动识别 |
| `check_columns` | object | `data`、`agc` 等检查专用列组，覆盖自动识别 |
| `factory_columns` | list | 参与 SNR/CTR/Noise 计算的列 |
| `factory_config` | object | 采样率与三个指标的截取时长 |
| `chip_info` | object | ADC 参数与按位段解析的物理量，见下 |
| `gain_tia_map` | object | 增益等级到 TIA 电阻的映射，见下 |
| `hr_ref_column` | object | 心率参考列 `{列名: 1-based 索引}`，evaluate 列名找不到时回退使用 |
| `spo_ref_column` | object | 血氧参考列 `{列名: 1-based 索引}`，同上 |

`check_columns.data` 会覆盖基于常见列名的自动识别。离线输入预检要求文件表头与展开后的
`columns` 列数和顺序一致；除完整 `REF_RESULT0`～`REF_RESULT15` 对应位置外，其他列名必须
完全一致。完整 REF 对应的这 16 个位置允许使用任意非空列名。

### chip_info 结构

`chip_info` 顶层是 ADC 全局参数，其余每个命名条目描述一个从 AGC/LED/physics 列按位段解析的物理量：

```yaml
chip_info:
  adc_full_scale: 8388608   # ADC 满量程
  adc_offset: 0             # ADC 偏置；CH*/Rawdata* 计算 PI 前减去该值，Ipd* 不减
  adc_vref: 1.8             # ADC 参考电压 (V)
  tia_ratio: 2              # TIA 比率

  gain:                     # 任意命名条目，名称即物理量名
    source: "AGC_INFO_CH{0-31}"  # 来源列（支持 {} 展开）
    bits: "[3:0]"           # 位段 [high:low]；null 表示整列直接使用
    type: "int"             # int 或 float
    unit: ""                # 单位字符串，仅用于展示
    desc: "增益等级"         # 说明文字
  led_current_sum:
    source: "AGC_INFO_CH{0-31}"
    bits: "[29:16]"
    type: "int"
    unit: "0.1mA"
    desc: "LED总电流"
  led_current_drv3:
    optional: true          # 标记可选；芯片不支持该量时缺省
  ipd_pA:
    source: "Ipd{0-31}"
    bits: null              # 整列直接使用
    type: "float"
    unit: "pA"
    desc: "光电流值"
```

内置条目常见名称：`gain`、`bg_cancel_level`、`dc_cancel_level`、`dc_cancel_code`、`led_current_sum`、`led_current_drv0/1/3/4`、`ipd_pA`。物理量换算关系（`check` 与 `analyze` 据此解释光学列）：

```text
rawdata_uv = (rawdata_value - adc_offset) / adc_full_scale * adc_vref * 1_000_000
ipd_pA     = rawdata_uv / (tia_ratio * gain_tia_map.map[gain]) * 1000
ctr        = ipd_pA * 1000 / led_current_sum      # 单位 nA/mA
```

### gain_tia_map 结构

```yaml
gain_tia_map:
  unit: "KΩ"   # 电阻单位，仅用于展示
  map:          # 增益等级 -> TIA 电阻值
    0: 10
    1: 25
    2: 50
    3: 100
    4: 250
    5: 500
    6: 1000
```

### hr_ref_column / spo_ref_column

`evaluate` 解析参考列与预测列时优先级为：命令行 `--ref-column-col/--pred-column-col` > 规则 `ref_column/pred_column` 列名 > chip 规则的 `hr_ref_column`/`spo_ref_column`（按 `type` 选择：先取同名列的 1-based 索引；列名不在映射中时取第一个有效索引）。因此即使输出 CSV 改了列顺序，只要索引正确，evaluate 仍能定位参考列。

## check 规则

可选顶层 `metric` 允许 `hr`、`spo2`，与显式 `--metric` 取值冲突时报错。默认血氧准确度列组为 5，
心率为 0，显式列名优先。血氧质量暂不评价，心率金标候选仅待复审。未启用准确度不生成空指标列。

路径：`rules/check/<name>.yaml`。check 规则描述芯片、列语义、检查阈值、时间戳/金标列和
准确度标定策略。它不描述本次运行的输入输出路径或并行控制；`-i/-o/--sort/--report/--sort-output/
--workers/-v` 必须由 CLI 或 API 传入。规则名按用户目录 → 包内目录查找，绝对路径直接使用。

```yaml
version: "1.0"
description: 默认数据质量、准确度与分拣规则
metric: hr
chip: gh3036
checks: [range, ipd, frame, center, acc, agc, ref]
issue_priority: [frame_fail, range_fail, acc_fail, timestamp_fail, frame_warning, reference_fail, acc_warning, center_fail, accuracy]
tolerance: 50
static_min: 5
ratios: {range: 1.0, frame: 1.0, center: 5.0, ipd: 1.0, acc: 1.0}
acc_axis: false
timestamp:
  column: null
  ratio: 20.0
  ms: null
  fail_ratio: 1.0
  base_ms: null
reference:
  hr_column: null
  spo2_column: null
  sample_rate: 25.0
  stale_seconds: 5.0
  step_threshold: 8.0
  warning_seconds: 10.0
scene_regex: null
accuracy:
  enabled: false
  ref_column: REF_RESULT0
  online_column: ALGO_RESULT0
  comp_column: COMP_RESULT0
  methods: [mae, within_5, within_10, within_15, rmse, correlation]
  inclusive: false
  marks:
    - {id: online_below_comp, left: online.within_5, operator: diff_gte, right: comp.within_5, threshold: 10.0,
       label: Online低于Comp 10个百分点, category: accuracy_online_below_comp}
    - {id: online_within_5_low, left: online.within_5, operator: lt, threshold: 80.0,
       label: Online ±5准确度低, category: accuracy_online_low}
    - {id: comp_within_5_low, left: comp.within_5, operator: lt, threshold: 80.0,
       label: Comp ±5准确度低, category: accuracy_comp_low}
```

### check 字段说明

| 字段 | 类型 | 说明 |
|---|---|---|
| `version` / `description` | string | 规则版本与说明 |
| `chip` | string | 默认芯片；命令行显式 `-c/--chip` 优先覆盖 |
| `checks` | list | `range,ipd,frame,center,acc,agc,ref` 检查项；准确度由 `accuracy.enabled` 控制 |
| `issue_priority` | list | 主要异常项与分拣类别优先级。支持 `frame_fail`、`range_fail`、`acc_fail`、`timestamp_fail`、`frame_warning`、`reference_fail`、`acc_warning`、`center_fail`、`accuracy`；显式顺序优先，未指定项按内置默认顺序追加。XLSX 报告的分类表顺序沿用 `issue_priority`，准确度 category 沿用 `accuracy.marks` 声明顺序 |
| `tolerance` / `static_min` | number | Ipd 误差容忍度（pA）与 ACC 静止最小连续帧数 |
| `ratios` | object | `range/frame/center/ipd/acc` 异常比例阈值 |
| `acc_axis` | bool | 是否把 ACC 单轴异常计入结果 |
| `timestamp` | object | 时间戳 `column`、间隔 `ratio/ms`、`fail_ratio` 和 `base_ms` |
| `reference` | object | HR/SpO2 金标列及采样率、停滞时长、阶跃阈值、起始 WARNING 窗口时长 |
| `scene_regex` | string | 从文件相对路径提取 `scene` 场景的正则 |
| `accuracy` | object | Online/Comp vs Ref 准确度和标定规则，见下 |

`accuracy.ref_column`、`online_column`、`comp_column` 是数据列名，不是列索引；check CLI 不再
覆盖这些准确度列配置。`methods` 支持 `std`、`rmse`、`mae`、`mape`、
`bias`、`correlation`、`r2` 以及 `within_N`（例如 `within_5`、`within_12.5`）。
`thresholds` 是自定义准确度指标列表，每项格式为 `{name: xxx, value: N}` 或
`{name: xxx, percent: N}`，且只能二选一；`inclusive` 控制所有阈值边界是否使用 `<=`。
`marks` 中 `id` 和 `category` 都必须唯一且为安全的单段目录名。每项支持单条件简写或组合条件两种写法。

| 字段 | 类型 | 说明 |
|---|---|---|
| `marks[].match` | string | 组合模式：`all`（全部条件同时满足，默认）或 `any`（任一条件满足） |
| `marks[].conditions` | list | 条件列表；每项含 `left`、`operator`、`threshold`（可选 `right`）。提供 `conditions` 时不能再提供单条件的 `left/operator/threshold/right`；两者都不提供则校验失败。单条件 mark 可继续使用单条件简写（等价于 `match: all` + 单个条件） |

单条件简写直接提供 `left`、`operator`、`right`、`threshold` 声明单个条件：路径格式为
`online.<metric>` 或 `comp.<metric>`；单值运算支持 `lt/lte/gt/gte`，差值运算支持
`diff_gte/diff_gt`，比例运算支持 `ratio_lt/ratio_lte`。二元运算必须提供 `right`；缺失指标
或除零时不命中。旧的 `comparison/metric/min/min_gap` 格式不再兼容。

组合条件示例（`match: all` 全部满足 / `match: any` 任一满足）：

```yaml
marks:
  - id: online_and_comp_low
    match: all
    conditions:
      - {left: online.within_5, operator: lt, threshold: 80.0}
      - {left: comp.within_5, operator: lt, threshold: 80.0}
    label: Online与Comp ±5准确度均低
    category: accuracy_both_low
  - id: online_or_comp_low
    match: any
    conditions:
      - {left: online.within_5, operator: lt, threshold: 80.0}
      - {left: comp.within_5, operator: lt, threshold: 80.0}
    label: Online或Comp ±5准确度低
    category: accuracy_either_low
```

匹配按声明顺序取首个命中；组合 mark 在精简总表中展示全部可计算条件数值（四舍五入到两位小数后逗号连接），
全部不可计算时留空；单条件 mark 展示单个数值。
命中后主要异常项先按 `issue_priority` 选择类别；其中 `accuracy` 再按 `marks` 声明顺序选择具体标定，
并以该 `category` 作为分拣目录名。`issue_priority` 只需列出要调整的项，未列出的合法项会按内置默认顺序追加；
需要提高某个准确度标定的优先级时，将 `accuracy` 前移，并在 `marks` 中调整声明顺序即可。

### check 规则与 CLI 合并

业务策略采用“显式 CLI > YAML > 内置默认值”。`-c/--chip` 只有在命令行显式传入时覆盖 YAML；
未传入则使用 YAML 的 `chip`。准确度相关配置不提供 CLI 覆盖项，统一使用 YAML 的 `accuracy`
块，以保证指标、阈值和 `marks` 声明顺序来自同一份规则文件。

以下字段禁止写入 check YAML：`input`、`output`、`sort`、`report`、`sort_output`、`workers`、
`verbose` 以及 `rule` 本身。这些字段属于本次运行上下文；`--sort` 未显式给 `--report` 时，
会自动读取本次 check 生成的报告路径（文件输入取其父目录，目录输入取输入目录）。

## parse 规则

路径：`rules/parse/<name>.yaml`。把日志行用正则转换为一组列，输出 CSV。

### 单 pattern 规则

```yaml
version: "1.0"
description: GH3220 日志
chip: gh3220            # 等价于 target_chip；指定后输出完整芯片列格式
regex: '^\[(.+?)\]\s+GH3220:\s*(\d+),(\d+),(\d+),(\d+)$'
columns: [timestamp, red, ir, green, aux]
separator: ','          # 默认逗号
```

`regex` 捕获组数量可以等于展开后的 `columns` 数量（逐列映射）；也可以只用一个捕获组，再按 `separator` 拆分为多列。`chip` 与 `target_chip` 互为兼容字段，给解析命令提供默认目标芯片。

指定 `chip`/`target_chip` 后，输出按目标芯片 `columns` 的完整列顺序，未匹配列填 0，并写入 info 行 + header 行（与 chip 规则一致）。命令行 `-c/--chip` 不会覆盖规则里的 `chip/target_chip`。

### 多 pattern 规则

同一日志分别生成多组 CSV：

```yaml
version: "1.0"
description: 同时解析 PPG 和算法输出
target_chip: gh3036
patterns:
  ppg:
    regex: '^PPG:(\d+),(\d+)$'
    columns: [red, ir]
    separator: ','
  result:
    regex: '^RESULT:(\d+),(\d+)$'
    columns: [ref, pred]
    separator: ','
```

多 pattern 模式以 pattern 名区分输出，每个 pattern 输出文件名为 `{原文件名}_{pattern名}.csv`。每个 pattern 都支持捕获组逐列映射或单捕获组按 `separator` 拆列。`validate` 和规则保存 API 会逐项检查捕获组与列数是否匹配。

### 字段说明

| 字段 | 类型 | 说明 |
|---|---|---|
| `version` | string | 规则版本 |
| `description` | string | 说明；`--strict` 要求存在 |
| `regex` | string | 单 pattern 的正则 |
| `columns` | list | 单 pattern 的输出列名（支持 `{start-end}` 展开） |
| `separator` | string | 单捕获组拆分多列的分隔符，默认 `,` |
| `chip` / `target_chip` | string | 目标芯片；指定后输出完整芯片列格式 |
| `patterns` | dict | 多 pattern 配置，键为 pattern 名 |
| `patterns.<name>.regex` | string | 该 pattern 的正则 |
| `patterns.<name>.columns` | list | 该 pattern 的输出列名 |
| `patterns.<name>.separator` | string | 该 pattern 的分隔符，默认 `,` |

## classify 规则

路径：`rules/classify/<name>.yaml`。分类支持两套结构：简单的 `filename/data_columns/structure/rules`，以及功能更完整的 `extract/classify` 流程。两套可共存于同一规则文件；存在 `classify` 时独占执行（`rules` 被跳过，未命中返回 `default`），否则使用简单 `rules`。

### 简单分类

```yaml
version: "1.0"
filename:
  regex: '(\d{8})_(\w+)_(\w+)\.csv'
  fields: [date, subject, motion]

data_columns:
  - name: motion
    source: filename
    type: string
    match:
      sit: [sit, sitting]
      walk: [walk, walking]

structure:
  sit: ''
  walk: ''
  posture: "sit|stand|walk"   # posture/ 及其下 sit/stand/walk 子目录（| 分隔多个子目录）

rules:
  - target: '{motion}'
    use_filename: true
  - target: 'posture/{level}'   # {level} 必须出现在 target 中，conditions 才会求值
    conditions:
      level:
        normal: "spo2_median >= 95"
        low: "spo2_median < 95"

default: unclassified
```

`conditions` 的键（如 `level`）是占位符名，必须出现在对应 `target` 中（如 `{level}`）才会求值；条件表达式引用 `extract` 或 `data_columns` 提取的变量（上例 `spo2_median` 见下文提取示例）。

### 提取与条件分类

```yaml
version: "1.0"
extends: posture_patterns.yaml   # 递归合并基础规则
target_chip: gh3036              # 可选，指定芯片规则以决定 CSV 读取格式（info_row/header_row/delimiter/columns）

extract:                          # 提取变量供 classify 条件使用
  - name: spo2_median
    function: calculate_median
    params:
      column: REF_RESULT5
      column_col: 50             # 列名找不到时回退的 0-based 位置索引
      samples: 50
  - name: posture
    function: extract_from_path
    params:
      patterns:
        sit: [静坐]
        supine: [平躺]

classify:                         # 按条件匹配，命中即返回 target；存在时 rules 被跳过
  - target: '{posture}/normalSpO2'
    condition: 'spo2_median >= 95'
  - target: '{posture}/lowspo2'
    condition: 'spo2_median < 95'

accuracy:                         # 可选；启用 --accuracy 时计算准确度
  ref_column: REF_RESULT5         # 参考列名（classify 仅按列名读取）
  pred_column: ALGO_RESULT0       # 预测列名
  methods: [std, rmse, mae, within_3, correlation]
  thresholds:
    - { name: within_0.5, value: 0.5 }
    - { name: within_10_percent, percent: 10 }

default: unclassified
```

`extends` 递归合并基础规则；命令行 `--extend <patterns.yaml>` 可多次追加 patterns 到 `extract` 中含 `params.patterns` 的项。分类 `target` 是相对于输出目录的路径，`{变量名}` 会被提取值替换。`--copy`（默认）、`--move`、`--symlink` 决定文件落盘方式。

classify 的准确度按列名读取 `ref_column`/`pred_column`；如参考列名不在 CSV 中，请用命令行 `--ref-column`/`--pred-column` 指定，或改用 evaluate 规则（其 chip 规则的 `hr_ref_column`/`spo_ref_column` 支持按 1-based 索引回退）。

### 路径正则与文件重命名

当需要按多级目录结构重新组织文件时，用 `path.regex` 匹配文件相对输入目录的路径（目录分隔符统一为 `/`），提取的变量可在 `target`、`rename` 和条件中引用。`rename` 模板生成新的输出文件名，支持 `{filename}`（含扩展名）与 `{stem}`（不含扩展名）。

```yaml
version: "1.0"
path:
  regex: '(?P<race>\w+)/(?P<name>\w+)/(?P<scene>\w+)/[^/]+\.csv'
filters:
  min_rows: 100
  min_size_kb: 1
structure:
  placeholder: ""
rules:
  - target: '{scene}'
rename: '{race}_{name}_{scene}_{filename}'
```

输入 `asian/zhangsan/sit/data_001.csv` 输出 `sit/asian_zhangsan_sit_data_001.csv`；行数或大小不足的文件被跳过。`--dry-run` 可预览目标路径而不写入，`--conflict rename` 在路径冲突时追加 `_1`/`_2` 后缀。

### 字段说明

| 字段 | 类型 | 说明 |
|---|---|---|
| `version` | string | 规则版本 |
| `extends` | string | 基础规则文件名，递归合并 |
| `target_chip` | string | 可选，指定芯片规则以决定 CSV 读取格式 |
| `filename` | object | 文件名正则与字段 |
| `filename.regex` | string | 文件名正则 |
| `filename.fields` | list | 捕获组对应的字段名 |
| `path` | object | 相对路径正则与字段（匹配相对输入目录的路径，自动转换 `\` 为 `/`） |
| `path.regex` | string | 相对路径正则，支持命名捕获组 `(?P<name>...)` |
| `path.fields` | list | 位置捕获组对应的字段名（与命名组二选一） |
| `data_columns` | list | 数据列定义，见下 |
| `structure` | object | 目录结构；值为 `""` 或 `|` 分隔的子目录名 |
| `rules` | list | 简单分类规则（存在 `classify` 时被跳过；`--strict` 简单结构要求存在） |
| `rules[].target` | string | 分类目标路径，支持 `{变量}` |
| `rules[].use_filename` | bool | 使用文件名字段 |
| `rules[].conditions` | object | 条件占位符，键须出现在 target 中 |
| `extract` | list | 提取变量定义 |
| `extract[].name` | string | 变量名 |
| `extract[].function` | string | 提取函数名，见下表 |
| `extract[].params` | object | 函数参数 |
| `classify` | list | 条件分类规则（存在时独占执行） |
| `classify[].target` | string | 分类目标路径 |
| `classify[].condition` | string | 条件表达式 |
| `accuracy` | object | 准确度配置，见下 |
| `rename` | string | 输出文件名模板，支持 `{变量}` 及 `{filename}`/`{stem}`；省略时保留原文件名 |
| `filters` | object | 小文件过滤阈值 |
| `filters.min_rows` | int | 跳过行数少于该值的文件 |
| `filters.min_size_kb` | number | 跳过大小（KB）小于该值的文件 |
| `default` | string | 未匹配时的目录名 |

### data_columns 字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `name` | string | 变量名，供 target/condition 引用 |
| `source` | string | `filename` / `parent_dir` / `data`（默认 `data`） |
| `type` | string | `string`（默认）或 `int`（int 会转数值再统计） |
| `column` | string | `source=data` 时读取的列名 |
| `column_index` | int | 或 0-based 列索引，与 `column` 二选一 |
| `match` | object | 关键词匹配 → 类别名 `{类别: [关键词]}` |
| `regex` | string | 正则提取 |
| `group` | int | 捕获组序号（1-based） |
| `ranges` | object | 按列均值落入区间分类 `{类别: [最小, 最大]}` |
| `values` | list | 按列众数是否在列表中判定 |
| `compute` | string | 计算表达式（保留字段） |

### extract 函数

`CLASSIFY_FUNCTIONS` 注册的全部函数：

| function | 签名 | 说明 |
|---|---|---|
| `calculate_median` | `(df, column, samples=50)` | 指定列最后 N 个值的中位数 |
| `calculate_mean` | `(df, column)` | 指定列均值 |
| `calculate_std` | `(df, column)` | 指定列标准差 |
| `calculate_percentile` | `(df, column, percentile=50)` | 指定列百分位数 |
| `get_column_value` | `(df, column, row=-1)` | 指定列某行值 |
| `count_values` | `(df, column)` | 指定列值计数字典 |
| `extract_from_path` | `(file_path, patterns)` | 按路径关键词匹配类别，未匹配返回 `other` |
| `classify_by_range` | `(value, ranges)` | 按范围分类（一般不直接用作 extract） |

调用约定（`classifier._extract_values` 的分发逻辑）：

- `params` 含 `patterns` → 调用 `extract_from_path(file_path, patterns)`。
- `params` 含 `column` → 先按列名取列；列名不存在时用 `column_col`（0-based 位置索引）回退；随后以 `func(df, column, params.get("samples", 50))` 调用。该第三参数仅与 `calculate_median` 的 `samples` 形参匹配，因此：
  - `calculate_median` 正常工作（`samples` 默认 50）。
  - `calculate_percentile` 的第三参数落到 `percentile`（恒 50，显式 `percentile` 不生效）。
  - `get_column_value` 的第三参数落到 `row`（恒 50，显式 `row` 不生效）。
  - `calculate_mean`、`calculate_std`、`count_values` 不接收第三参数，column 分支会抛错并被跳过，当前不可用。
- 否则 → `func(df, **params)` 透传。

### accuracy 块

`--accuracy` 启用时按列名读取参考列与预测列计算准确度。`methods` 与 `thresholds` 的可用取值与 evaluate 规则完全一致（见 [evaluate 规则](#evaluate-规则)）。规则显式声明 `methods` 时替代默认方法，`thresholds` 则始终作为额外的自定义命名指标；命令行 `--accuracy-thresholds` 只替换 `methods` 中固定数值形式的 `within_N`，不会删除其他方法或命名的固定/百分比指标。

| 字段 | 类型 | 说明 |
|---|---|---|
| `ref_column` | string | 参考列名 |
| `pred_column` | string | 预测列名 |
| `methods` | list | 准确度方法列表 |
| `thresholds` | list | 自定义阈值指标 |

### 条件表达式语法

`classify[].condition` 与 `rules[].conditions` 中的条件使用安全 AST 求值器（非 `eval`，禁止代码注入）：

- 比较：`< <= > >= == !=`，支持链式 `a < b < c`
- 逻辑：`and` `or`（可组合）
- 算术：`+ - * / // % **`
- 常量：`True` `False` `None`
- 变量：`extract` 与 `data_columns` 提取的值

不支持函数调用、下标、属性访问；未定义变量求值失败记 warning 并判 `False`。示例：`spo2_median >= 90 and spo2_median < 95`。

## convert 规则

路径：`rules/convert/<name>.yaml`。转换顺序为：读取输入 → 合并 `extra_source` →（若配置 `split`）先分割 → 每段分别执行：映射列 → 计算 `computed` 列 → `expand_repeat` 频率扩展 → `forward_fill` 前值填充 → 按目标芯片列补 0 并排序 →（若配置 `classify`）最后对每段转换结果分类并写入 `{输出目录}/{类别路径}/{输出文件名}`。每段独立执行 `forward_fill`，避免帧边界串值。

```yaml
version: "1.0"
description: 第三方 CSV 转 GH3036
target_chip: gh3036

csv:
  info_row: 0
  header_row: 1
  data_start_row: 2
  delimiter: ','
  encoding: utf-8

column_mapping:
  time: TimeStamp
  frame_cnt: FRAME_ID
  acc[0]: ACCX          # [] 是字面量，acc[0] 即源列名
  acc[1]: ACCY
  acc[2]: ACCZ
  rawdata[{0-1}]: Rawdata{0-1}   # 仅展开花括号，得 rawdata[0] -> Rawdata0
  polar_hr: REF_RESULT0

computed:
  FLAG0: 'status * 1'
  TEMP: 'raw_temp / 100'

expand_repeat:
  polar_hr: 25          # 每个值重复 25 次对齐高采样率列

forward_fill:
  - polar_hr
split:
  by_column: frame_cnt  # 先分割再转换；值命中或方向反向时开始新段（须为映射前的源列名）
  column_value: 0
  column_direction: increasing  # increasing/decreasing，可选

classify:
  default: unclassified
  extract:
    - name: spo2_median
      function: calculate_median
      params:
        column: REF_RESULT5   # 转换后的目标列名
  classify:
    - target: normal
      condition: 'spo2_median >= 95'
    - target: lowspo2
      condition: 'spo2_median < 95'
```

也可用等长的 `source_columns` 和 `target_columns` 代替 `column_mapping`。映射后缺失的目标芯片列补 0，多余列被丢弃。

### 字段说明

| 字段 | 类型 | 说明 |
|---|---|---|
| `version` | string | 规则版本 |
| `description` | string | 说明 |
| `target_chip` | string | 目标芯片，输出按其 `columns` 排序与补列 |
| `csv` | object | 输入 CSV 解析配置（`info_row`/`header_row`/`data_start_row`/`delimiter`/`encoding`） |
| `column_mapping` | object | 源列 → 目标列映射（支持 `{start-end}` 展开） |
| `source_columns` / `target_columns` | list | 等长列表，与 `column_mapping` 二选一 |
| `computed` | object | 计算列，见下 |
| `expand_repeat` | object | 列重复扩展 `{列: 次数}` |
| `forward_fill` | list | 前值填充列 |
| `split` | object | 先分割再转换；支持 by_column/by_size/by_time 三选一，by_column 可按值和方向组合 |
| `classify` | object | 转换后分类配置；支持完整 classify 规则参数 |
| `extra_source` | object/list | 外部参考文件合并，见下 |

### split

`split` 让 convert 在合并 `extra_source` 之后、映射列之前把数据切成多段，每段独立完成
映射、`computed`、`expand_repeat`、`forward_fill` 与芯片列输出，并写出
`<输出名>_<序号>.csv`。适用于按帧分割：`forward_fill` 不会把上一帧末尾的值带入下一帧。

`by_column` 与 `time_column` 必须使用映射前的源列名（即 `column_mapping` 左侧的列名）。

| 字段 | 说明 |
|---|---|
| `by_column` | 按列值分割（须为映射前的源列名）；`column_value` 为该列触发新段的值（默认 0） |
| `column_direction` | 可选；`increasing` 表示当前值小于前值时切分，`decreasing` 表示当前值大于前值时切分；仅用于 `by_column` |
| `by_size` | 按行数分割（正整数） |
| `by_time` | 按时间分割（秒，正数），需配合 `time_column` |

三种模式互斥。规则配置 `split` 时优先于 CLI `--split`；`--split` 仅在未配置规则
`split` 时按转换后的行数分割输出（仅合并模式）。

`column_value` 与 `column_direction` 同时配置时采用 OR 组合：任一条件命中就开始新段，
边界按原始行序排序并去重，边界行作为新段首行。相等值、空值和非数字相邻对不触发方向切分。

### classify

`classify` 让 convert 在转换完成（含 `split` 分段转换）后，对每个转换结果执行分类，并写入
`{输出目录}/{类别路径}/{输出文件名}`。块内支持**完整的 classify 规则参数**，与 classify 规则
文件同构：

| 参数 | 说明 |
|---|---|
| `filename` / `path` | 文件名/相对路径正则与字段，供 `{变量}` 引用 |
| `data_columns` | 数据列提取（`source` 支持 filename/parent_dir/data） |
| `structure` + `rules` | 简单分类：`rules[].target` 按变量解析，支持 `use_filename` |
| `extract` + `classify` | 条件分类：`extract` 提取变量，`classify` 按条件匹配 target |
| `rename` | 输出文件名模板，支持 `{变量}` 与 `{filename}`/`{stem}`；未配置时沿用原输出名 |
| `default` | 未匹配任何条件时的输出目录名（默认 `unclassified`） |

与 classify 命令的关键区别：`extract` 直接作用于**转换后的内存 DataFrame**，其中基于列参数
的函数（如 `calculate_median`）作用于转换后的 DataFrame，`params.column` 必须使用转换后的
目标列名（如 `REF_RESULT5`）；基于文件路径的函数（`params.patterns`）仍基于源文件路径。
`filename`/`path` 仍基于源文件路径（目录模式下 `path.regex` 匹配相对输入目录的路径）。
配置 `classify` 后，该源相对路径只用于提取变量，不参与输出布局，转换结果直接写入
`{输出目录}/{类别路径}/{输出文件名}`。分类条件未命中时直接写入输出根目录下的 `{default}`
目录，保证转换产物不丢失。目录批处理中分类输出若发生同名冲突，会追加递增序号避免覆盖；
单文件转换继续沿用原目标文件名。`rename` 生成新的输出文件名（split 分段时追加 `_{序号}`）。
`split` 与 `classify` 可同时配置：先分割并逐段转换，再对每段独立分类。
若内嵌 `classify` 配置了 `filters.min_rows` 或 `filters.min_size_kb`，过滤也在逐段转换后、
分类写出前执行：行数按转换后的 DataFrame 计算，大小按输出 CSV 配置序列化后的字节数计算。
不满足任一阈值的分段不会生成文件；保留的分段沿用原始分段序号，全部分段均不满足时该源
文件记为跳过。

合并模式没有单一源文件：`filename`/`path` 分类在合并模式下基于输出文件名解析（通常无法命中，
落入 `default` 目录），条件分类（`extract`/`classify`）与数据列分类仍正常工作。

### computed 公式

公式按空白与 `+ - * /` 切分为 token：列名取该列数值，数字字面量取字面值，**无法识别的 token 按 0**，除零时把除数的 0 替换为 1。**不支持括号、函数或 `**`**。例如 `'raw_temp / 100'`、`'status * 1'`。解析失败整列填 0 并记 warning。

### extra_source

`extra_source` 可为单个对象或对象列表，把同目录下的金标等外部 CSV 按键左连接到主文件：

```yaml
extra_source:
  - name: spo2_ref            # 名称，用于对齐错误报告（缺省时回退到 description）
    pattern: '*.csv'           # glob 匹配（与 suffix/path 三选一）
    required_columns: [时间]   # 候选文件必须包含全部列
    any_required_columns: [SpO2, O2 饱和度]  # 至少命中其中一列
    csv:
      header_row: 1
      data_start_row: 2
      delimiter: ','
      encoding: utf-8
    align:
      left_on: time           # 主文件对齐列
      right_on: 时间          # 外部文件对齐列
      right_extract: '(\d{2}:\d{2}:\d{2})'  # 用第一个捕获组归一化右侧键
    column_mapping:
      SpO2: ref_spo2          # 外部列 -> 合并后中间列
```

| 字段 | 说明 |
|---|---|
| `name` | 来源名称，用于对齐错误报告 |
| `description` | `name` 缺省时回退使用 |
| `path` | 固定文件；相对路径以主文件目录为基准，优先级高于 `suffix`/`pattern` |
| `suffix` | 在主文件同目录匹配文件名后缀 |
| `pattern` | 在主文件同目录使用 glob 匹配 |
| `required_columns` | 候选文件必须包含全部列 |
| `any_required_columns` | 候选文件至少包含其中一列 |
| `csv` | 外部文件的表头、数据行、分隔符和编码 |
| `align.left_on` / `right_on` | 主文件与外部文件的对齐列（必须同时提供） |
| `align.left_extract` / `right_extract` | 可选正则；用第一个捕获组归一化对齐键 |
| `column_mapping` | 外部列到合并后中间列的映射 |

解析时排除主文件自身，按排序后的第一个合规候选文件合并；外部键重复时保留最后一行。没有匹配的数据补 0。如果找到外部文件但所有映射列均无有效数据，`convert` 会写出 `extra_source_align_errors.csv`，记录原始文件、对比文件、来源名和失败原因。

## evaluate 规则

路径：`rules/evaluate/<name>.yaml`。评估规则定义参考列、预测列、异常阈值、场景分类和准确度方法。`--type` 默认随 `hr`/`spo2` 选内置 `evaluate_hr.yaml`/`evaluate_spo2.yaml`，可用 `--rule` 覆盖。

```yaml
description: 心率准确度评估
type: hr
ref_column: REF_RESULT0
pred_column: ALGO_RESULT0

anomaly:
  diff_threshold: 30
  stale_minutes: 2
  sample_rate: 25

classify:
  by_directory:
    walk: [walk, walking, 步行]
    sit: [sit, sitting, 静坐]
  by_filename:
    run: [run, 跑步]

methods: [mae, within_5, within_10, within_15, std, rmse, correlation]
thresholds:
  - { name: within_0.5, value: 0.5 }
  - { name: within_10_percent, percent: 10 }

first_output_time: true
default_category: other
```

### 字段说明

| 字段 | 类型 | 说明 |
|---|---|---|
| `description` | string | 说明；`--strict` 要求存在 |
| `type` | string | `hr` 或 `spo2` |
| `ref_column` / `pred_column` | string | 默认参考列和预测列；CLI `--ref-column/--pred-column` 可覆盖 |
| `anomaly` | object | 参考值异常检测阈值，见下 |
| `classify` | object | 按目录和文件名关键词分类，见下 |
| `classify_rule` | string | 保留字段，当前 evaluate 不会读取；场景分类请用 `by_directory`/`by_filename` |
| `methods` | list | 准确度方法，见下 |
| `thresholds` | list | 自定义阈值指标，见下 |
| `first_output_time` | bool | 是否统计首次有效输出时间 |
| `default_category` | string | 未匹配场景分类，默认 `other` |

### anomaly 字段与默认值

参考列与预测列解析优先级：CLI `--ref-column-col/--pred-column-col` > 规则列名 > chip 规则 `hr_ref_column`/`spo_ref_column`（按 `type` 选择：先取同名列的 1-based 索引；列名不在映射中时取第一个有效索引）。

| 字段 | hr 默认 | spo2 默认 | 说明 |
|---|---:|---:|---|
| `diff_threshold` | 30 | 5 | 相邻结果差分异常阈值 |
| `stale_minutes` | 2 | 2 | 结果长时间不变的判定时长（分钟） |
| `sample_rate` | 25 | 25 | 异常时长换算使用的采样率 |

### classify 匹配规则

`classify` 配置 `by_directory` 与 `by_filename` 两个关键词映射（`{类别: [关键词]}`）。`by_directory` 按父目录名（转小写）子串匹配；未命中再按 `by_filename`（文件名 stem 转小写）子串匹配；仍未命中用 `default_category`。

### methods 可用取值

| method | 说明 |
|---|---|
| `std` | 误差标准差 |
| `rmse` | 均方根误差 |
| `mae` | 平均绝对误差 |
| `mape` | 平均绝对百分比误差（%） |
| `bias` | 偏差（平均误差） |
| `correlation` | 相关系数 |
| `r2` | 决定系数 R² |
| `within_N` | 默认统计误差 `|ref-pred| < N` 的样本占比（%），如 `within_5`、`within_10`；使用 `--accuracy-inclusive` 后改为 `<= N` |

规则显式声明 `methods` 时优先使用规则配置；未指定时默认 `[std, rmse, mae, within_5, within_10, within_15]`。内置 SpO2 evaluate 规则显式使用 `within_3`、`within_6`、`within_9`，因此未提供命令行阈值时仍保留 `3/6/9`。显式 `--accuracy-thresholds` 只替换固定数值形式的 `within_N`，其他方法保持原顺序。

### thresholds 自定义指标

`thresholds` 是列表，每项至少含 `name`，并二选一提供阈值来源：

```yaml
thresholds:
  - { name: within_0.5, value: 0.5 }          # 默认：|ref-pred| < value 的占比(%)
  - { name: within_10_percent, percent: 10 }  # 默认：|ref-pred| < |ref|*percent/100 的占比(%)
```

`thresholds` 中的自定义命名固定阈值和百分比阈值不会被 `--accuracy-thresholds` 替换；
`--accuracy-inclusive` 会把它们和 `within_N` 一并切换为 `<=`，默认
`--accuracy-strict` 均使用 `<`。未指定命令行阈值时，只有整个 `methods` 缺失或为空才使用
包含 `within_5`、`within_10`、`within_15` 的默认方法；显式配置 `methods: [mae]` 等列表时，
不会自动补充固定 `within_N` 方法。

准确度计算会先统一处理参与的列：没有任意一个 finite 且非 `0` 值的列被禁用，不参与
边界、比较或汇总。剩余全部启用列共同确定首尾共享边界，即首个和最后一个“所有启用列
均为 finite 且非 `0`”的行，所有列使用同一切片；切片中间的 `0` 保留参与正常误差计算，
`NaN`/`Inf` 只在具体参考列与预测列配对计算时过滤。

## analysis 规则

路径：`rules/analysis/<name>.yaml`。分析规则声明功能类型、输入列、启用的内置检测器、阈值、采样与离线策略，以及结构化原因条件。`type=other` 时必须通过 `--rule` 指定分析规则；`type=hrv` 使用 `inputs`/`criteria` 等专用字段，见下文 HRV 分析规则。

```yaml
version: "1.0"
type: hr
description: 心率原始数据、准确度与动态 PSD 诊断

columns:
  reference: REF_RESULT0
  prediction: ALGO_RESULT0
  timestamp: TimeStamp
  ppg_patterns: ["^Ipd\\d+$", "^CH\\d+$", "^Rawdata\\d+$"]
  acc: [ACCX, ACCY, ACCZ]

detectors: [integrity, raw_signal, reference, accuracy, motion, hr_psd]

sampling:
  sample_rate: 25
  infer_timestamp_unit: auto

offline:
  enabled: true

thresholds:
  error: 10
  pi_low: 0.5
  ref_min: 30
  ref_max: 220

causes:
  - id: data_incomplete
    title: 原始数据缺失、断帧或时间戳异常
    origin: raw
    priority: 95
    when: {feature: data_complete, op: eq, value: false}
    actions: [检查采集链路和传输缓存，重新采集完整且时间连续的数据]
  - id: low_perfusion
    title: 静态场景灌注不足
    origin: raw
    priority: 82
    when:
      all:
        - {feature: scene, op: eq, value: static}
        - {feature: pi_low, op: eq, value: true}
    actions: [保持末梢温暖并稳定佩戴，待灌注恢复后重新测量]
  - id: frequency_lock
    title: 算法出值可能跟随运动主频
    origin: algorithm
    priority: 75
    when: {feature: psd_locked, op: eq, value: true}
```

### 字段说明

| 字段 | 类型 | 说明 |
|---|---|---|
| `version` | string | 规则版本 |
| `type` | string | `hr` / `spo2` / `other` / `hrv` |
| `description` | string | 说明；`--strict` 要求存在 |
| `columns` | object | 输入列映射，见下 |
| `detectors` | list | 启用的内置检测器，见下 |
| `sampling` | object | 采样配置，见下 |
| `offline` | object | 离线策略，见下 |
| `thresholds` | object | 诊断阈值，见 [analyze 命令](cmd_analyze.md#配置判断阈值) |
| `causes` | list | 结构化原因条件，见下 |

### columns 字段

| 键 | 类型 | 说明 |
|---|---|---|
| `reference` | string | 参考列 |
| `prediction` | string | 预测列 |
| `timestamp` | string | 时间戳列（可选） |
| `ppg_patterns` | list | PPG 列正则列表，匹配 `Ipd*`/`CH*`/`Rawdata*` |
| `acc` | list | 三轴 ACC 列 |

光学列的数据语义固定如下：`CH*` 默认视为 Rawdata，和 `Rawdata*` 一样在计算 PI 前减去 chip 规则的 `chip_info.adc_offset`；`Ipd*` 单位是 pA，不能再减 ADC 偏置。内置规则会识别这三类列，结构化结果通过 `pi_by_channel` 和 `pi_units` 保留逐通道值与单位。

### detectors 可用取值

| detector | 适用 | 说明 |
|---|---|---|
| `integrity` | hr/spo2 | 完整性（缺失、断帧、时间戳） |
| `raw_signal` | hr/spo2 | 原始信号质量（平线、饱和、基线漂移、PI） |
| `reference` | hr/spo2 | 参考值范围、有效比例、跳变、停滞 |
| `accuracy` | hr/spo2 | 准确度与异常分段 |
| `motion` | hr/spo2 | 运动幅度；SpO2 超限直接判测试条件不满足 |
| `hr_psd` | 仅 hr | 心率锁频、牵引、谐波判断 |
| `channel_consistency` | 仅 spo2 | 双波长一致性 |

`hr_psd` 只适用于心率；SpO2 或未声明该检测器的自定义功能不会执行心率锁频、牵引和谐波判断。SpO2 内置规则把 `motion_rms` 超限作为静止测试条件不满足，优先于准确度异常归因，并以 `pi_low` 检查静止双波长数据的最低通道 PI。

### sampling 字段

连续段内按 `sampling.window_seconds`（默认 8 秒）分窗。帧计数回绕需声明
`frame_modulus`，步长用 `frame_step`（默认 1）。`timestamp_unit` 可设为
`s`、`ms`、`us`。以下配置仅适用于三轴以 g 为单位、量程为 ±4 g 且同步采样的设备。

```yaml
sampling:
  sample_rate: 25
  timestamp_unit: ms
  acc_unit: g
  acc_range_g: 4
  acc_synchronous: true
  acc_normal_axis: [0, 0, 1]
  window_seconds: 8
```

也可用 `acc_timestamp` 声明同单位的独立三轴时间列，并配置 `acc_delay_ms`
（ACC 减 PPG）和 `acc_tolerance_ms`。三轴单位支持 `g`、`mg`、`m/s2`。
缺少量程、单位或同步依据时，实测场景为未知。可用 `acc_sample_rate` 声明三轴采样率，
用 `acc_freeze_seconds` 设置冻结持续时间（默认 2 秒）。姿态角以三轴均值和正常方向的
夹角计算，`thresholds.orientation_deg` 默认 30 度。未标定正常方向时姿态未知。
在 `columns` 中可声明 `green`、`red`、`ir` 和 `valid_flag`。分窗原波与滤波
结果使用 0.5–4 Hz 四阶零相位 Butterworth，舍弃两端各 1 秒。PI 为滤波信号标准差
除以去偏置后的直流中位数绝对值，按百分比报告。未知场景的 PI 仅供观察。


| 字段 | 类型 | 说明 |
|---|---|---|
| `sample_rate` | int | 采样率；`--sample-rate` 优先，未配置时从时间戳推导 |
| `infer_timestamp_unit` | string | 保留字段，当前未读取；时间戳单位由代码按量级自动推断 |

### offline 字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `enabled` | bool | 是否允许自动调用离线算法升级（仅 `hr` 生效；`--no-offline` 强制关闭） |

### causes 字段

```yaml
causes:
  - id: data_incomplete          # 唯一标识
    title: 原始数据缺失           # 显示标题
    origin: raw                  # raw | reference | algorithm
    priority: 95                 # 优先级，数值越大越先匹配
    when: {feature: data_complete, op: eq, value: false}  # 结构化条件
    actions: [检查采集链路]       # 改善措施；仅 raw 写入报告，algorithm 不能声明
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | string | 唯一标识 |
| `title` | string | 显示标题 |
| `origin` | string | `raw` / `reference` / `algorithm`；`algorithm` 不能声明 `actions` |
| `priority` | int | 优先级，数值越大越优先匹配 |
| `when` | object | 结构化条件，见下 |
| `actions` | list | 改善措施；`algorithm` 不能声明，运行时仅 `raw` 来源的措施写入报告 |

### when 条件结构

`when` 是结构化条件，**不会执行任意表达式**。基本形式：

```yaml
when: {feature: <特征名>, op: <操作>, value: <值>}
```

组合形式（`when` 的值可取以下任一）：

```yaml
when:
  all: [<条件>, <条件>]   # 全部满足
```

```yaml
when:
  any: [<条件>, <条件>]   # 任一满足
```

```yaml
when:
  not: <条件>             # 取反
```

`origin` 只能是 `raw`、`reference` 或 `algorithm`。可用 `op`：`eq`、`ne`、`lt`、`le`、`gt`、`ge`、`in`、`not_in`、`between`、`exists`。

心率 Polar 参考检查使用 `ref_min/ref_max`、`ref_valid_ratio`、`ref_stale_seconds` 和 `ref_jump_per_second`。局部越界或跳变样本从准确度中隔离，仅产生人工复审警告；它不会覆盖原始/PSD 原因、结论或证据图。只有有效比例低于 `ref_valid_ratio` 或全局无有效值时，才停止参考归因。

心率规则支持 `at_least` 组合条件，用于要求多个独立证据，例如佩戴松动和佩戴过紧至少命中两个候选事实。活动事实为 `activity`；近轨、调光与接触相关事实包括 `near_zero_ratio`、`near_full_ratio`、`agc_change_count`、`agc_change_ratio`、`pulse_amplitude`、`pulse_compressed` 和 `channel_dropout`。算法分支还可使用 `rise_lag`、`recovery_lag`、`output_plateau`，但算法来源规则的 `actions` 会被代码强制清空。

`thresholds` 控制诊断敏感度。完整默认值、调高/调低的影响和判断流程见 [analyze 命令](cmd_analyze.md#配置判断阈值)。修改后应使用正常与异常小样本验证，不能把阈值变化解释为算法优化。

### HRV 分析规则（`type: hrv`）

`type: hrv` 不执行心率/血氧诊断检测器，而是读取 Device/Polar RRI 序列，做分段对齐、不一致拍剔除和达标判定。`analyze --type hrv` 默认加载 `rules/analysis/analysis_hrv.yaml`；自定义规则用 `--rule` 指定。

```yaml
version: "1.0"
type: hrv
description: PPI/HRV 分段对齐与达标分析

inputs:
  mode: prealigned
  path_regex: '(?P<name>[^/]+)_prealigned\.csv'
  name_group: name
  device_column: device
  polar_column: polar_raw
  polar_base_column: polar_base
  use_polar_base: false

alignment:
  segment_beats: 50
  continuity_penalty: 4.0
  clean: true
  trim: true
  mae_bad_ms: 22
  lag_range: 150

artifacts:
  enabled: true
  residual_ms: 40
  use_residual: true
  use_missed: true
  use_extra: true
  use_ectopic: true

criteria:
  - {metric: mae, op: "<", threshold: 15, pass_ratio: 1.0, label: "MAE<15ms"}
  - {metric: abs_rmssd_diff, op: "<=", threshold: 6, pass_ratio: 0.9}
  - {metric: abs_rmssd_diff, op: "<=", threshold: 3, pass_ratio: 0.6}

reports:
  xlsx: true
  ppt: true
  charts: true
```

#### inputs

`mode: prealigned`：`path_regex` 相对 `--input` 根目录匹配文件（统一使用 `/`），`name_group` 指定的命名捕获组作为记录名；未指定 `category_group` 时用记录名 `_` 之前的前缀作为分类。一条匹配文件视为一条记录。

`mode: separate`：`device` 和 `polar` 分别声明输入；二者都支持单个映射或映射列表。每个来源有自己的 `path_regex`，读取器按 `pair_key`（默认 `name`）指定的命名捕获组把两侧文件配对。列表形式允许在同一次分析中混用 CSV、芯片帧流和日志。

```yaml
inputs:
  mode: separate
  pair_key: pid

  device:
    - path_regex: 'device/csv/(?P<pid>[^/]+)/.*\.csv'
      format: csv
      rri_name: RRI
    - path_regex: 'device/chip/(?P<pid>[^/]+)/.*\.csv'
      format: chip
      chip: gh3036
      sample_rate: 25
      frame_column: frame_cnt
      rri_name: rri

  polar:
    - path_regex: 'polar/(?P<pid>[^/]+)/HR_.*\.txt'
      format: log
      parse_rule: polar_hr
      rri_column: rr
      contact_column: sc
      contact_values: ["1"]
```

单侧来源字段：

| 键 | 类型 | 说明 |
|---|---|---|
| `path_regex` | string | 必填，相对 `--input` 的路径正则；必须包含 `pair_key`/`name_group` |
| `format` | string | `csv`、`chip` 或 `log` |
| `chip` | string | `format: chip` 必填，指定芯片型号并加载 `rules/chip/<chip>.yaml` |
| `rri_name` | string | CSV 列名；chip 的名称前缀，找不到同名列时会尝试展开 `rri[0]`… |
| `rri_columns` | list | 多列 RRI；支持 `{0-3}` 展开，优先于 `rri_name` |
| `valid_column` | string | 有效拍数列；chip 默认取芯片规则 `rri.valid_column` |
| `frame_column` | string | 帧号列；chip 默认取芯片规则 `rri.frame_column` |
| `sample_rate` | number | 芯片发布采样率；与 `frame_column` 一起按发布相位过滤 |
| `phase` | int | 发布相位；不填时自动推断，需要 `sample_rate` |
| `parse_rule` | string | log 格式引用的 `rules/parse/<name>.yaml` 规则 |
| `parse` | object | log 格式直接写在 HRV 规则里的内联解析规则：`regex`、`columns`、可选 `separator` |
| `regex` / `columns` | string / list | log 格式的内联正则与列名简写；与 `parse`/`parse_rule` 三选一 |
| `rri_column` | string | log 解析结果中作为 RRI 的列名，log 格式必填 |
| `contact_column` / `contact_values` | string / list | log 接触质量过滤；例如 Polar 的 `sc` 只保留 `1` |
| `rr_min_ms` / `rr_max_ms` | number | RRI 有效范围，默认 300 / 2000 ms |
| `delimiter` / `encoding` | string | 自定义 CSV 分隔符与编码 |
| `header_row` / `data_start_row` | int | 自定义 CSV 行号；chip 来源默认使用芯片规则的 `rri` 配置 |

`format: chip` 使用芯片规则 `rri` 段提供的帧流布局（列、有效拍数列、帧号列、采样率）。`rules/chip/gh3036.yaml`、`gh3220.yaml` 和 `gh3036_evk.yaml` 已提供默认 `rri` 声明，可在来源中覆盖。芯片规则本身没有 `rri` 时，来源至少应提供 `rri_columns`、`frame_column` 和 `sample_rate`。

`format: log` 复用工具现有的 `core.parser.LogParser`，支持三种声明方式且三者互斥：

1. `parse_rule` 引用已有 parse 规则；
2. `parse` 在 HRV 规则内直接写内联解析规则；
3. `regex` + `columns` 简写。

内置 `rules/parse/polar_hr.yaml` 可直接解析 Polar `HR_*.txt` 的 `HR, RR, MS, SC` 四列。内联示例：

```yaml
polar:
  path_regex: 'polar/(?P<pid>[^/]+)\.log'
  format: log
  parse:
    regex: 'RR=(?P<rr>\d+(?:\.\d+)?)'
    columns: [rr]
    separator: ','
  rri_column: rr
```

读取 CSV/芯片文件统一复用 `utils.csv_handler`，解析日志统一复用 `core.parser` 和 parse 规则；路径发现只使用 `path_regex`，不写死文件名。

#### alignment / artifacts

| 键 | 默认 | 说明 |
|---|---:|---|
| `segment_beats` | 50 | 每段拍数 |
| `continuity_penalty` | 4.0 | 跨段 lag 连续性惩罚 λ |
| `clean` | true | 对齐前对两侧做 interpolate 伪影清洗 |
| `trim` | true | 裁剪首尾不可对齐段 |
| `mae_bad_ms` | 22 | 裁剪判据：段内 MAE 超过该值 |
| `lag_range` | 150 | 局部 lag 搜索半径（拍） |
| `artifacts.enabled` | true | 是否剔除不一致拍 |
| `artifacts.residual_ms` | 40 | 主判据 `|device-polar|` 阈值 |
| `use_residual` / `use_missed` / `use_extra` / `use_ectopic` | true | 各剔除判据独立开关 |

#### criteria

每条标准包含 `metric`、`op`、`threshold`、`pass_ratio` 和可选 `label`：

| 字段 | 说明 |
|---|---|
| `metric` | `mae`、`abs_rmssd_diff`、`rmssd_device`、`rmssd_polar`、`mae_before`、`abs_rmssd_diff_before`、`artifact_ratio`、`n` |
| `op` | `<`、`<=`、`>`、`>=`、`==`、`!=` |
| `threshold` | 阈值 |
| `pass_ratio` | 通过率，可写 0~1 或 0~100；按“满足标准的文件数 / 总文件数”判定 |
| `label` | 表格和 PPT 显示名；不填时按指标自动生成 |

单条记录只有在全部标准都满足时标记为“达标”；整批达标要求每条标准都达到自己的 `pass_ratio`。

#### reports

| 键 | 默认 | 说明 |
|---|---:|---|
| `xlsx` | true | 生成 `hrv_result.xlsx`（简表/详细/说明） |
| `ppt` | true | 生成 `analysis_report.pptx`，复用现有模板 |
| `charts` | true | 生成 `figures/hrv/` 下的对齐、剔除和汇总图 |

预对齐输入可在 `inputs` 中声明 `device_unit`、`polar_unit`（`ms` 或 `s`），
以及 `device_timestamp`、`polar_timestamp` 和 `timestamp_unit`（`ms`、`s`、`us`）。
独立来源在每侧声明 `interval_unit`、`timestamp_column` 和 `timestamp_unit`。
单位默认毫秒。预对齐保留同一行的对应关系，有一侧无效时同步排除该行。
延迟为设备减参考，只有两侧时间锚点均有效时才计算。

`hrv_events.csv` 记录原始行号（数据区从 1 开始）、列名、间期、单位、时间锚点、
清洗原因、配对编号、对侧事件编号、段号、拍偏移、时延、伪影与保留状态。
同一时间锚点、列名和间期重复出现标记为重复上报。仅凭长短间期只能提示疑似漏拍或多拍。
`hrv_summary.json` 中的 `trace` 分列记录原始数、有效数、插值数、配对数和保留数。
HRV 输出还包括 `hrv_summary.json` 和 `hrv_summary.csv`。`--report markdown` 时只生成 Markdown，不生成 PPT。

## 验证能力与限制

```bash
ghealth_tool validate path/to/rules/convert/custom.yaml
ghealth_tool validate path/to/rules/parse/custom.yaml --strict
```

验证器根据路径中是否包含 `chip`/`parse`/`classify`/`convert`/`evaluate`/`analysis` 判断类型，因此建议自定义文件也保留类型目录。各类型校验内容：

| 类型 | 必需字段 | `--strict` 额外要求 |
|---|---|---|
| `chip` | `version`、`chip`、`csv`（为 dict 时含 `header_row`/`data_start_row`）、非空 `columns` | 无 |
| `parse` | `version`；单 pattern：`regex`、`columns`；多 pattern：非空 `patterns` 字典，每项含 `regex`/`columns` | `description` |
| `classify` | `version`；非空 `structure`，或同时提供 `extract`/`classify` 列表，或纯 `patterns` 关键词库（非空字典，每项为非空字符串列表） | 简单结构需 `rules` |
| `convert` | `version`；`column_mapping` 或同时提供 `source_columns`/`target_columns`（等长） | 无 |
| `evaluate` | `type` ∈ {hr, spo2}、`ref_column`、`pred_column` | `description` |
| `analysis` | `version`、`type` ∈ {hr, spo2, other, hrv}；hr/spo2/other 需要 `columns`、非空 `detectors`、`thresholds`（可选，为映射）、非空 `causes`（每项含 `id`/`title`/`origin`/`when`，`algorithm` 不能有 `actions`）；hrv 需要有效 `inputs` 和非空 `criteria` | `description` |

parse 会额外校验正则可编译、捕获组数量与 `columns` 数量匹配（单捕获组多列时要求 `separator` 非空）。convert 会校验 `source_columns`/`target_columns` 等长、`extra_source` 结构与 `align.left_on`/`right_on` 配对。classify 会额外校验 `path.regex` 可编译、`filters.min_rows`/`min_size_kb` 为非负数、`rename` 为字符串。

`version` 字段除 `chip` 外仅用于 `validate` 校验，加载后不保留在规则对象中；`chip` 加载时缺省为 `1.0`。

已知限制：

- 验证器不读取真实数据，因此不能发现列名不匹配、分类条件无结果或外部数据无法对齐。
- `evaluate` 和 `analysis` 支持结构验证，但仍需使用目标命令对小样本验证列和阈值。
- `classify` 的条件表达式、提取函数和扩展 patterns 需要实际分类运行验证。
- `computed` 公式和 `extra_source` 对齐是否正确只能通过实际转换与输出报告确认。

验证通过后仍应检查输出列顺序、文件数量、报告中的跳过原因和少量数据值。

## 配置加载（v1.5.0+）

新增统一配置加载机制，支持分层配置和 YAML 合并：

### 使用方式

```python
from health_tools.utils.config_loader import load_config, validate_config

# 加载配置（三层优先级）
config = load_config(
    default_config=Path("defaults.yaml"),  # 预设配置
    user_config=Path("my_config.yaml"),    # 用户配置
    cli_args=args                           # 命令行参数
)

# 验证必需字段
validate_config(config, [
    "inputs.raw_dir",
    "inputs.rule_file",
    "outputs.root"
])
```

### 优先级

```
命令行参数 > 用户配置 > 预设配置
```

嵌套字典深度合并，非字典值直接覆盖。

### 典型配置结构

Skills 配置示例（见 `.agents/skills/*/configs/`）：

```yaml
project:
  name: "项目名称"
  chip: gh3036

inputs:
  raw_dir: "/path/to/data"
  rule_file: "/path/to/rule.yaml"

outputs:
  root: "./output"

selection:
  strategy: first_after
  parameters:
    after_seconds: 10.0
  gates:
    - type: out_by
      threshold: 15.0
```

### 数据选择策略

`selection` 部分配置数据取值策略：

**策略类型**

| 策略 | 说明 | 参数 |
|------|------|------|
| `first_after` | 首个稳定后取值 | `after_seconds` |
| `last_stable` | 最后稳定值 | `window`, `threshold` |
| `stable_median` | 稳定段中位数 | `window`, `threshold` |
| `stable_mean` | 稳定段均值 | `window`, `threshold` |
| `segment_median` | 时间段中位数 | `start_seconds`, `end_seconds` |

**门限条件**

| 类型 | 说明 | 参数 |
|------|------|------|
| `out_by` | 误差过滤 | `threshold`, `mode` |
| `stability` | 稳定性过滤 | `threshold` |
| `snr` | SNR 过滤 | `threshold` |

Python API 使用：

```python
from health_tools.utils.selection import SelectionStrategy, SelectionConfig, apply_selection

config = SelectionConfig(
    strategy=SelectionStrategy.FIRST_AFTER,
    parameters={"after_seconds": 10.0},
    gates=[
        SelectionGate(type="out_by", threshold=15.0, mode="exclude")
    ]
)

result_df = apply_selection(df, config, value_col="spo2", ref_col="ref_spo2")
```

## 规则生成辅助（v1.5.0+）

`init-rule` 命令提供规则生成辅助流程：

### 工作流

```bash
# 1. 扫描原始数据
ghealth_tool init-rule scan --raw-dir data/ --out scan.json

# 2. 生成规则草稿
ghealth_tool init-rule draft --scan scan.json --chip gh3036 --out draft.yaml

# 3. 回答问题（编辑 draft.answers.json）

# 4. 应用答案生成规则
ghealth_tool init-rule apply --draft draft.yaml --answers draft.answers.json --out rule.yaml
```

### 自动推断

工具识别常见列名模式：

- 时间：`time`, `timestamp`, `秒`
- 血氧：`spo2`, `血氧`
- 心率：`hr`, `heartrate`, `心率`
- 参考值：`ref`, `reference`, `参考`

未能推断的列生成问题列表，需用户回答。

### 生成的规则格式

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
  - name: Reference
    role: reference
```

详见 [init-rule 命令](cmd_init_rule.md)。

## 增强统计（v1.5.0+）

`metrics` 命令提供多指标组合和过滤器：

### 指标注册

Python API 支持自定义指标：

```python
from health_tools.core.metrics import get_registry

def custom_metric(df):
    return df["value"].std()

registry = get_registry()
registry.register_metric("std_dev", custom_metric)
registry.register_profile("custom", ["mae", "rmse", "std_dev"])
```

### 过滤器

```python
from health_tools.core.metrics import create_out_by_filter, create_snr_filter

filters = [
    create_out_by_filter(threshold=10.0),
    create_snr_filter(threshold=0.5)
]

results = compute_metrics(df, ["mae", "rmse"], filters=filters)
```

### 配置示例

```yaml
enhanced_metrics:
  enabled: true
  profiles: [basic, accuracy]
  filters:
    out_by: 15.0
    snr: 0.5
```

详见 [metrics 命令](cmd_metrics.md)。
