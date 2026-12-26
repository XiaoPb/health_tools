# analyze 命令

自动编排数据检查、准确度评估、原始信号诊断和必要的离线 PSD 分析，输出结构化明细、证据图和中文报告。`--type hrv` 时改为执行 PPI/HRV 分段对齐、伪影剔除和达标分析。别名：`ana`。

```bash
ghealth_tool analyze -i <输入CSV或结果目录> -o <输出目录> [options]
```

| 选项 | 说明 |
|---|---|
| `-i, --input` | 原始 CSV 文件/目录，或已有 offline 结果目录 |
| `-o, --output` | 分析输出目录；带状态清单时可断点续跑 |
| `--type` | `hr`、`spo2`、`other` 或 `hrv`，默认 `hr` |
| `--rule` | analysis 规则文件；`other` 类型必填；`hrv` 自定义输入声明或达标标准时使用 |
| `--chip` | 芯片型号；心率/血氧分析使用；`hrv` 的芯片来源在规则中声明 |
| `--scene` | `auto`、`static`、`dynamic`，默认 `auto` |
| `--activity` | `auto`、`rest`、`walk`、`run`、`cycle`、`strength`、`interval`、`recovery`、`other`；显式值优先于路径和运动特征 |
| `--sample-rate` | 覆盖采样率 Hz；`hrv` 的采样率在规则来源中声明 |
| `--ref-column` | 覆盖分析规则的参考列。内置 HR 使用 `REF_RESULT0`，SpO2 使用 `REF_RESULT5` |
| `--pred-column` | 覆盖分析规则的算法列。内置 HR 使用 `ALGO_RESULT0`，SpO2 使用 `ALGO_RESULT5` |
| `--timestamp-column` | 指定时间戳列 |
| `--focus` | 强制深度分析的带目录 glob，可重复；零匹配直接失败 |
| `--classify-rule` | 分类 YAML 规则；`categories` 中可用正则、标签和优先级 |
| `--classify` | 分类覆盖规则 `name=regex`，可重复，优先级高于 YAML |
| `--include-category` | PPT 额外展示指定分类记录，可重复；默认只展示 normal 中低准确度记录 |
| `--ppt-template` | 可选外部 PPTX 模板，依次为封面、含证据区的内容页和结束页。占位符需与原生模板匹配，仅用于常规非 HRV 报告 |
| `--ppt-layout` | 带对象占位符的内容版式编号，从 0 起，默认 5 |
| `--report` | `markdown`、`pptx`、`xlsx` 或 `all`，默认 `all` |
| `--offline-version` | 离线算法版本；未指定时使用芯片默认版本 |
| `--no-offline` | 禁止自动离线 PSD 升级 |
| `--check-report` | 复用已有 check 总表 CSV、XLSX 或摘要 JSON，精简表仅补充异常明细；可与输入数据目录分离 |
| `--offline-result` | 复用已有离线跑库结果目录，不再次跑库 |
| `--figure-dir` | 复用已有 PNG 目录，可重复指定 |
| `--fast-report` | 仅用已有 `--check-report` 和 `--figure-dir` 快速生成 PPT；不执行分析主流程 |
| `--resume/--no-resume` | 是否复用输出目录已完成阶段，默认启用 |
| `--restart` | 清理分析状态和中间产物后重新开始，不删除外部输入 |
| `--workers` | 数据检查工作数，默认 4 |
| `--accuracy-thresholds` | 固定准确度阈值，逗号分隔，默认 `5,10,15` |
| `--accuracy-inclusive/--accuracy-strict` | 阈值边界包含/严格模式；默认 strict，即 `abs(error) < threshold` |
| `-v, --verbose` | 显示文件级结果 |

## 路径分工

`--input` 只负责提供待分析源数据，可以是原始 CSV 目录，也可以是已有 offline 结果目录。`--check-report`、`--offline-result` 和 `--figure-dir` 都是独立输入，允许来自不同目录；其中 `--figure-dir` 可重复，便于拼接多批证据图。`--fast-report` 只读取 `--check-report` 和 `--figure-dir`，输出 `analysis_report.pptx` 与 `fast_report_manifest.csv`，不跑检查、评估、离线升级或 Markdown 报告。

原始 CSV 目录支持从 root 下的相对目录识别场景标签：`root/<场景>/<人名>/<数据.csv>`、`root/<场景>/<数据.csv>` 和 `root/<人名>/<场景>/<数据.csv>`。目录名命中内置别名（如 `静息`、`静止`、`跑步`、`步行`、`骑行`、`恢复`、`static`、`dynamic`）时，标签写入报告的 `scene_label`，并转换为 `static` 或 `dynamic` 参与规则判断；人名或未知目录不会被误判为场景。场景优先级为显式 `--scene static|dynamic`、路径场景、离线/PSD 场景、原始特征推断；`--scene auto` 不覆盖路径场景。

分析会在检查后生成 `classification_manifest.csv/json`，并将文件复制到 `classified/normal`、`classified/acc_warning`、`classified/centered` 或 `classified/other`。默认检查阶段使用 `TimeStamp` 列和 40 ms 时间戳基准；该基准只用于完整性检查，不会强制重采样。

输出目录与输入目录可以不同，也可以嵌套，但分析会自动排除输出目录及其子树，不把既有分析产物再次当作原始 CSV。原始文件不会被移动、改名或覆盖。

## HRV 分段对齐分析（`--type hrv`）

`analyze --type hrv` 读取 Device/Polar RRI 配对，执行伪影清洗、DP 分段对齐、首尾裁剪和不一致拍剔除，再按规则中的达标标准统计通过率，并生成 xlsx、PPT 和 Markdown。该分支不执行心率/血氧检查、evaluate、离线 PSD 诊断。

```bash
ghealth_tool analyze -i data/ -o hrv_out/ --type hrv
ghealth_tool analyze -i data/ -o hrv_out/ --type hrv --rule custom_hrv.yaml
```

默认规则 `rules/analysis/analysis_hrv.yaml` 用 `path_regex: '(?P<name>[^/]+)_prealigned\.csv'` 读取 `--input` 下的预对齐 CSV，每个文件包含 `device` 和 `polar_raw` 列。文件发现只依赖规则中的路径正则，不写死文件名或目录。

设备与 Polar 分开时，规则使用 `inputs.mode: separate`，`device`/`polar` 各自支持单个来源或来源列表；每个来源用 `path_regex` 匹配文件，读取器按 `pair_key` 命名的捕获组配对。列表形式允许同一次分析混用不同类型的设备文件：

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
      chip: gh3036                 # 芯片解析必须指定型号
      sample_rate: 25
      frame_column: frame_cnt
      rri_name: rri
  polar:
    - path_regex: 'polar/(?P<pid>[^/]+)/HR_.*\.txt'
      format: log
      parse_rule: polar_hr         # 复用 rules/parse/polar_hr.yaml
      rri_column: rr
      contact_column: sc
      contact_values: ["1"]
```

- `format: csv`：`rri_name` 指定自定义 CSV 的 RRI 列；`delimiter`/`encoding`/`header_row` 可覆盖默认 CSV 布局。
- `format: chip`：必须指定 `chip` 型号并加载 `rules/chip/<chip>.yaml`；`rri` 段提供帧流列、有效拍数列、帧号列和默认采样率。`sample_rate` 与 `frame_column` 同时存在时按发布相位过滤，避免同一 RRI 包被重复读取。
- `format: log`：必须提供 `parse_rule`（引用已有 parse 规则）、`parse`（在 HRV 规则里直接写内联解析规则）或 `regex` + `columns`（简写）三选一，并用 `rri_column` 指定解析结果中的 RRI 列；`contact_column`/`contact_values` 可过滤接触失败拍。

字段、metric 取值和完整示例见 [rules.md](rules.md#hrv-分析规则type-hrv)。`criteria` 配置每条标准的 `metric`、`op`、`threshold` 和 `pass_ratio`（0~1 或 0~100）。默认标准为 MAE<15ms 全部通过、|RMSSD差|≤6ms 通过率≥90%、≤3ms 通过率≥60%。

输出：

- `hrv_summary.json` / `hrv_summary.csv`：逐记录指标与达标状态。
- `hrv_result.xlsx`：简表、详细、说明三个 sheet。
- `analysis_report.pptx`：复用现有 `analysis_report.pptx` 模板，页序为封面 -> 结果简表与达标状态 -> 方法与口径 -> 配对明细 -> 结束页。
- `analysis_report.md`：Markdown 摘要（`--report markdown/all`）。
- `figures/hrv/`：分段对齐、剔除前后和按文件汇总图。

HRV 不使用 `--check-report`、`--offline-result`、`--figure-dir` 或 `--fast-report`；`--chip` 和 `--sample-rate` 也不适用于 HRV，芯片型号与采样率必须在规则的输入来源中声明。`--report` 仍控制 Markdown/PPT 输出。

## 处理阶段

原始 CSV 先执行完整性、参考值、信号质量和准确度检查。普通文件在证据足够时结束；`--focus` 文件无论正常与否都会继续所有适用阶段。证据不足时，心率分析会把文件复制到输出工作区，再按指定或默认版本调用离线算法并分析 PPG/ACC PSD。源文件不会被移动或覆盖。

分析优先复用现有命令的 Python API，不启动 Click 子进程：

1. `check` 判断范围、帧、时间戳、ACC、居中和 Ipd 转换等基础数据问题；只有 `FAIL` 会进入异常归类，`WARNING` 保留为检查提示。
2. `evaluate` 提供逐文件准确度指标，合并 MAE、RMSE、标准差、相关性和有效样本数。
3. `plot` 生成报告证据图。报告正文主图固定优先使用跑库后的 PSD 时频图；找不到对应 PSD 图片时再复用已有 STFT/时频图，最后才现场生成 STFT。副图始终为当前记录单独调用 `plot --type time` 重新生成，不复用旧的 time 图片；副图可通过通道选择限制绘制内容，25 Hz 数据最多绘制 10 秒。
4. 心率文件在结论为“证据不足”或无法确定关键图表时优先离线升级，并引用 `plot --type psd` 的 PNG。显式使用 `--no-offline` 时报告会记录未执行原因。

报告只引用支撑当前原因的关键图。标准 PPT 页序为：封面 -> 结果简表与达标状态 -> 方法与口径 -> 整体准确度 -> 异常数据统计 -> 逐文件明细 -> 综合结论 -> 结束页；快速模式只保留封面、逐文件明细和结束页。结果简表按文件展示 MAE、最大误差和各准确度阈值的覆盖率，并以“各阈值覆盖率均为 100%”标记达标；方法与口径页说明 check、evaluate、原始信号、PSD 和结论优先级。每个唯一逻辑数据文件最多生成一页明细 PPT，不因 Polar warning 或其他附加证据额外分页；同一记录的主图、副图、复审警告和检查/诊断文字合并在该页。逻辑文件按规范化后的相对路径识别，斜杠形式或冗余 `./` 不会造成重复页，但不同目录下的同名文件仍分别报告。重复记录的图片、警告、备注和更具体的异常结论会合并保留。普通正常文件不额外生成图；异常文件、`--focus` 文件和已有 PSD 证据的“证据不足”文件才进入证据页。帧或时间戳异常无法由 `plot` 表达时，才单独生成采样间隔图。

## 判断流程与依据

分析按以下顺序执行，后续阶段不会覆盖优先级更高的可靠证据：

1. **输入可信度**：识别芯片信息行、列名、采样率和时间轴。采样率优先使用 `--sample-rate`，其次从时间戳推导，最后使用 analysis 规则的 `sampling.sample_rate`；无法可靠确定时停止依赖采样率的检测。
2. **基础数据检查**：调用 `check`。范围、帧、时间戳、ACC、居中和 Ipd 转换只有 `FAIL` 才作为异常原因；`WARNING` 只保留为提示。报告会引用 check 的说明、异常次数、最长连续帧和前 10 个异常帧位置。
3. **原始光学信号**：检查缺失、平线、饱和、基线漂移、通道一致性和运动幅度。`CH*` 默认按 Rawdata 解释；`CH*`/`Rawdata*` 计算 PI 前减去 chip 规则的 `chip_info.adc_offset`，`Ipd*` 已是 pA，不减 ADC 偏置。PI 只在静止场景使用，动态场景不把 PI 作为证据。
4. **参考数据**：检查参考值范围、有效比例、跳变和长时间不变化。Polar 局部异常只生成需人工复审的警告，并从准确度样本中隔离；全局分析、原结论和关键图表继续保留。只有 Polar 全局不可用或有效比例低于门槛时，才停止基于参考值的错误归因并输出“证据不足”。
5. **准确度和异常分段**：调用 `evaluate` 并计算逐样本绝对误差、MAE、最大误差、动态阈值占比以及持续异常区间。
6. **心率 PSD 证据**：普通文件仅在证据不足时升级，`--focus` 文件强制升级。离线算法只处理输出工作区副本；时频图统一由 `plot --type psd` 生成。SpO2 和未声明 `hr_psd` 的自定义规则不会使用心率锁频检测。
7. **结论合成**：按原因优先级匹配结构化条件，依次输出参考数据问题、原始数据问题、算法异常机制、算法性能极限、未发现异常或证据不足。

心率活动细分保留 `--scene static|dynamic` 的兼容行为，并用 `--activity` 补充静息、步行、跑步、骑行、力量、间歇和恢复阶段。佩戴松动和佩戴过紧均至少需要两个独立证据；单一 AGC 变化、低 PI 或基线漂移不会直接形成佩戴结论。骑行/力量场景中的低 PI、脉搏幅度压缩、近 0 或通道掉线可提示疑似压迫，动态场景中的 AGC 不稳定、基线漂移、掉线和运动频谱污染可提示疑似松动。

心率原始证据包括 IPD 去基线后的周期变化（默认幅度阈值 2 uA）和 AGC 在 5 秒窗口内连续变化超过 5 次；这些结果记录在诊断特征中，单独命中时只作为 supporting evidence。

诊断原因按规则里的 `priority` 从高到低匹配，先命中的原因生效。`origin=algorithm` 的原因只在原始数据、参考数据和算法异常条件都成立时才参与匹配。

结论依据遵循以下优先级：

| 情况 | 结论 | 依据与限制 |
|---|---|---|
| Polar 局部越界、跳变或可疑停滞 | 保留原分析结论 + Polar 警告 | 异常位置不参与准确度；警告要求人工复审，不作为错误归因 |
| Polar 全局不可用或有效比例不足 | 证据不足 | 禁止基于 Polar 评价算法性能，要求人工复审 |
| 非 Polar 参考值越界、缺失或长期不变 | 参考数据问题 | 不使用该参考值评价算法性能 |
| 原始数据异常且存在采集措施 | 原始数据问题 | 给出佩戴、静止、遮光、采集链路或时间对齐措施 |
| 原始数据异常但没有可行改善措施 | 算法性能极限 | 说明适用场景，不给算法优化建议 |
| 原始与参考正常，算法误差异常且 PSD/时域证据充分 | 算法异常机制或算法性能极限 | 只说明锁频、牵引、谐波、跳变等可能机制 |
| 所有适用检查正常 | 未发现异常 | 列出已完成的检查范围 |
| 缺列、缺采样率、缺 PSD 或证据冲突 | 证据不足 | 列出缺失项；心率优先尝试附 PSD 图 |

## SpO2 静止测试约束

SpO2 只支持静止测试。三轴 ACC 合成幅度的归一化波动达到 `motion_rms` 阈值，或显式指定 `--scene dynamic` 时，直接报告“SpO2 仅支持静止测试，当前运动幅度过大”，即使当前算法值与参考值一致也不会判为正常。证据图默认使用 `plot --type ac`，并给出保持受测者、佩戴部位和设备静止后重新采集的措施。

血氧原始数据还会检查低灌注相关信号质量、双波长平线或饱和、红光/红外一致性、基线漂移、遮光和佩戴变化。静止场景下以有效光学通道中的最低 PI 与 `pi_low` 比较，任一关键通道低于门槛即报告低灌注。算法原因仍只说明可能机制，不输出算法优化或调参建议。

血氧诊断模块提供 ACC 静止/运动幅度判定和 FFT 通道能量/主峰清晰度特征；运动条件与静止条件分开解释，弱通道只作为信号质量证据，不作为临床判断。

## 配置判断阈值

内置规则位于 `rules/analysis/analysis_hr.yaml` 和 `analysis_spo2.yaml`。建议复制到用户规则目录后修改，不直接改包内文件：

```bash
ghealth_tool config --init
ghealth_tool validate ~/.ghealth_tools/rules/analysis/custom_spo2.yaml
ghealth_tool analyze -i data/ -o analysis/ --type spo2 \
  --rule ~/.ghealth_tools/rules/analysis/custom_spo2.yaml
```

常用阈值及影响如下。数值是内置默认值；“更严格”表示更容易报告异常，不代表算法性能发生变化。

| 阈值 | HR | SpO2 | 判断与配置影响 |
|---|---:|---:|---|
| `missing_ratio` | 0.01 | 0.01 | 全表缺失或断帧允许比例；调低会更容易判数据不完整 |
| `flat_ratio` | 0.98 | 0.98 | 通道等于首值的比例达到该值判平线；调低更严格 |
| `saturation_ratio` | 0.01 | 0.01 | 达到 ADC 满量程 98% 的样本比例；调低更严格，仅在 chip 提供满量程时生效 |
| `baseline_drift_ratio` | 0.50 | 0.50 | 首尾均值差相对信号跨度的比例；调低更容易报告基线漂移 |
| `pi_low` | 0.50 | 0.50 | 静止场景 PI 低于该值判低灌注；SpO2 使用有效光学通道的最小 PI，调高更严格，动态场景不使用 |
| `motion_rms` | 0.10 | 0.10 | ACC 合成幅度标准差相对中位幅度；调低更容易判动态，SpO2 超限直接判测试条件不满足 |
| `error` | 10 bpm | 3 | 单样本绝对误差阈值；调低会增加异常样本和异常分段 |
| `error_min_seconds` | 5 | 5 | 异常至少持续的秒数；调高会过滤更短的瞬时误差 |
| `ref_min` / `ref_max` | 30 / 220 | 70 / 100 | 参考值有效范围；收窄范围会隔离更多局部样本 |
| `ref_valid_ratio` | 0.80 | 0.80 | 有效参考样本占比下限；调高后更容易判参考全局不可用 |
| `ref_stale_seconds` | 120 | 120 | 参考值连续不变的最长允许时长；调低更容易判参考停滞 |
| `ref_jump_per_second` | 20 | 5 | 参考值每秒最大跳变量；超限位置隔离并警告，调低更严格 |
| `jump_per_second` | 20 | 5 | 算法结果折算到每秒的最大跳变量；调低更容易报告跳变 |
| `channel_correlation` | - | 0.30 | 双波长相关性低于该值判不一致；调高更严格 |
| `psd_clarity` | 3 | - | 心率 PSD 峰值相对频谱基线的清晰度；调高会要求更清晰的主峰 |
| `psd_lock_hz` | 0.20 | - | PPG 与 ACC 主频差小于该值计为锁频；调高更容易命中锁频 |
| `psd_pull_hz` | 0.50 | - | 锁频阈值之外、该值以内计为频率牵引；调高扩大牵引范围 |
| `psd_presence` | 0.60 | - | 清晰 PPG 峰出现帧占比；调高更容易判峰断裂或宽频噪声 |

阈值修改后先运行 `ghealth_tool validate`，再用已知正常和已知异常的小样本各验证一次。阈值只改变诊断和归因的敏感度，不能用于绕过“算法原因不提供优化建议”的限制。

## 输出

- `analysis_summary.json`：完整特征、原因、证据、警告和结论。
- `file_diagnosis.csv`：逐文件结论摘要及独立警告列。
- `segment_diagnosis.csv`：异常时间段。
- `figures/`：每个文件的证据图。
- `analysis_report.md`、`analysis_report.pptx`：按 `--report` 生成。
- `stages/`：check、evaluate 和离线升级的中间产物。

`--type hrv` 另外输出 `hrv_summary.json`、`hrv_summary.csv`、`hrv_result.xlsx`，以及 `figures/hrv/`；页序为封面 -> 结果简表与达标状态 -> 方法与口径 -> 配对明细 -> 结束页。HRV 不产生 `analysis_summary.json` 和 `file_diagnosis.csv`。

## 准确度统计口径

原始数据评估、已有 PSD、自动 offline 升级、结构化 CSV，以及 Markdown/PPT 报告始终使用
同一组 `--accuracy-thresholds` 和 strict/inclusive 配置。默认阈值为 `5,10,15`；strict
模式按 `abs(error) < threshold` 计入，指定 `--accuracy-inclusive` 后改为
`abs(error) <= threshold`。CSV、Markdown 和 PPT 的阈值列随实际配置动态生成，不固定为
`±5/±10/±15`。

准确度输入列如果没有任意一个 finite 且非 `0` 的值，则整列禁用，不参与边界、比较或
汇总。剩余全部启用列共同确定首尾共享边界，即首个和最后一个“所有启用列均为 finite 且
非 `0`”的行；所有列使用同一切片。切片中间的 `0` 保留并参与正常误差计算，`NaN`/`Inf`
仅在每个比较对象成对计算时过滤。

PSD 中 Polar 启用时，为所有启用的 Online、Offline、Comp 分别计算 `vs Polar`；Polar
禁用时，只有 Online 和 Offline 均启用才回退为 `Online vs Offline`。每个比较对象分别使用
自己的 `samples` 对场景、整体和报告指标加权；未启用或无有效配对样本的比较不会以零值
补入。尚未执行自动离线算法时，报告可保留 Offline 状态并明确标记“未执行”，但不会伪造
其准确度样本。

汇总内容包含整体及各场景准确度对比表，并按上述激活条件动态显示比较行。每个比较对象
显示 MAE、最大误差及当前阈值对应的准确度占比。

汇总同时包含按原始数据、参考数据和算法性能边界归类的异常统计。PPT 将异常归类和整体准确度拆成独立内容页，避免压缩多列准确度表；表格使用紧凑行高、按内容分配列宽，并将单元格文字水平和垂直居中。

Polar 警告不会替换原分析结论。存在局部 Polar 异常的文件仍保留原原因、证据文字和关键图表，并在 Markdown、PPT、JSON 和逐文件 CSV 中并列显示警告及异常位置。

算法原因只说明可能机制和证据，不输出算法优化方向。原始数据问题才会给出采集、佩戴、参考设备或时间对齐措施；没有可行原始数据措施时，报告为算法性能极限或证据不足。

PPT 正文按模板现有槽位填写活动、文件名、精简 check 结果、诊断正文、主图和副图。主图使用 PSD/已有时频图，副图为本次报告重新生成的时间片段图；图片等比居中，不修改模板中的 Logo、页脚、字号或槽位边界。结果简表页与方法页复用同一正文模板，只填充标题、正文和表格，不新增母版。每条数据只保留一页正文，算法原因页不会显示建议行。

本报告属于工程数据诊断，不诊断血管疾病、心律失常或临床状态。心律不齐只可表述为参考数据可能受影响并建议人工复核。

## 已有产物快速模式

CSV、check 报告、离线跑库结果和 PNG 可以来自不同目录：

```bash
ghealth_tool analyze -i E:/data/fail_category -o E:/reports/analysis \
  --check-report E:/data/fail_category/check_report.csv \
  --offline-result E:/data/01-10 --figure-dir E:/data/01-10/plots \
  --report pptx --no-offline
```

输出目录中的 `analysis_state.json` 记录阶段状态。报告生成失败后再次使用相同参数并保留
`--resume` 会复用已完成阶段；需要完全重跑时使用 `--restart`。

`--no-resume` 会拒绝复用已有状态，适合显式阻止断点续跑。`analysis_state.json` 记录 `discover`、`check`、`raw`、`evaluate`、`offline`、`plot`、`diagnose`、`report` 的阶段机状态，重载时运行中的阶段会回退为失败，以免把半成品当作已完成结果。

`--fast-report` 的图片匹配规则是先去掉文件名前缀中的数字序号（如 `0001_`），再把 `文件相对路径` 或 `文件名` 里的 `/`、`\\` 统一替换成 `_` 进行匹配；不带 `_time` 的 PNG 视为主图，`*_time.png` 视为副图。主图或副图如果各自匹配到多张，会在清单里标记为歧义并跳过。


## 核账与复查

常规 HR、SpO2 报告使用相同的逐文件记录。`--report xlsx` 和 `all` 生成
`analysis_report.xlsx`，含逐文件结论、准确度及窗口表。缺少有效配对时误差留空。
`segment_diagnosis.csv` 的 kind 区分误差段和信号窗口，二者不能相加作为样本数。
窗口的 start_row、end_row 从 0 计数，含开始、不含结束。已确认静止且波形可用时，
每份记录各选首个异常窗和对照窗绘图。检查步骤失败的原因保存在 features.stage_errors。
`analysis_manifest.json` 记录输入、产物哈希、规则、列、采样、分母和阶段状态。
HRV 逐拍核对见 `hrv_events.csv`。同配置复现需显式使用 [preflight](cmd_preflight.md)。
常规 PSD 性能比较不签发复现通过判定。
