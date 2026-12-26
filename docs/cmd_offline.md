# offline 命令

调用离线算法工具 `TEE_Algorithm.exe` 跑库，并可整理结果、生成 PSD 时频图、统计在线/离线准确度。

## 用法

```bash
ghealth_tool offline -i <input_dir> -c <chip> [options]
ghealth_tool offline --list [--chip <chip>]
```

## 参数

| 参数 | 说明 |
|------|------|
| `-i/--input` | 输入数据目录 |
| `-o/--output` | 输出结果目录，默认 `<input>_offline_result` |
| `-c/--chip` | 芯片型号，如 `gh3036`、`gh3220` |
| `--version` | 算法版本，覆盖配置中的默认版本 |
| `--versions` | 多个算法版本，逗号分隔，如 `v1,v2` |
| `--all-versions` | 运行当前芯片已配置的全部版本 |
| `--hba-fs` | 采样率，默认由算法或规则决定 |
| `--scene-en` | 场景适配开关，`0=关`、`1=开` |
| `--ch-num` | 有效 PPG 通道数 |
| `--ref-col` | 源 CSV 中金标列索引，1-based，覆盖芯片配置 |
| `--ppg-offset` | PPG 自动识别通道的固定偏移，非负整数，默认 `0` |
| `--ppg-map` | 覆盖已声明 PPG 通道，可重复使用，格式为 `ppg_chN=列名或0-based索引` |
| `--no-accuracy` | 跳过准确度统计 |
| `--accuracy-thresholds` | 固定准确度阈值，逗号分隔，默认 `5,10,15` |
| `--accuracy-inclusive/--accuracy-strict` | 阈值边界包含/严格模式；默认 strict，即 `abs(error) < threshold` |
| `--no-plot` | 跳过 PSD 时频图绘制 |
| `--no-run` | 跳过跑库，直接整理/统计/绘图已有结果 |
| `--list` | 列出可用芯片和版本 |
| `--timeout` | 外部工具超时时间；显式设置时固定使用该值 |
| `--settle-timeout` | 外部工具异常返回后等待输出稳定的时间，默认 10 秒 |
| `--workers` | 并行线程数，最多 8，范围 1-8，默认 8 |
| `-v/--verbose` | 详细输出 |

当前没有 `offline` 的短别名。

未显式指定 `--timeout` 时，50 个及以下合规输入文件使用 300 秒；超过 50 个后，每增加
一个文件增加 20 秒。显式 `--timeout` 不参与自动扩展。

## 并行调度

根目录 CSV 单独组成一个任务，每个递归包含 CSV 的一级子目录分别组成任务。仅有根目录时
使用单线程。指定 `--workers 1` 时所有任务串行执行。多任务按稳定顺序进入队列，最多并发运行 `--workers` 个任务，默认 8。每个任务
使用已通过预检的独立副本。输出目录应位于输入目录之外。

为避免外部工具同时清理或覆盖同一个输出目录，每个任务先写入版本目录下的内部隔离层：

```text
<版本输出>/.offline_tasks/<task-id>/raw
```

任务 ID 保留 Unicode 文字；空格、`&`、括号等连续的不适合作为任务目录名的标点会压缩为
一个 `_`。极长任务名会按 Windows 单路径组件限制安全截断，并追加稳定的短哈希，避免组件
超限，也避免不同长名称在截断后发生碰撞。

跑库完成后再单线程整理和合并到最终的 `数据整理/`。所有任务和合并都成功时删除
`.offline_tasks`；任何任务失败或最终目标文件冲突时保留该目录，供排查原始输出。删除
`.offline_tasks` 不会删除同级的 `offline_logs`。

## 输出流程

1. 输入预检：按芯片规则严格校验 CSV 表头，并备份不合规文件。
2. 跑库：调用配置目录中的 `TEE_Algorithm.exe`。
3. 整理：将离线输出整理到结果目录。
4. PSD：默认生成 PSD 时频图，使用 `--no-plot` 可跳过。
5. 准确度：默认生成 `accuracy_report.csv`，使用 `--no-accuracy` 可跳过。

外部算法使用参数列表直接启动，不经过 Windows Shell。因此，路径中的 `&` 不会被解释为
命令分隔符，中文、空格和特殊字符会作为完整的 argv 参数原子传递。程序只在支持文件计数
和结果序号映射时，排除系统代码页（`mbcs`）无法编码的 CSV；不会因此从输入目录移动或
屏蔽这些文件。外部老旧 EXE 能否自行枚举和处理这些路径仍取决于其自身能力，需用实际版本
验证。

每个任务在对应版本输出目录下写入独立日志：

```text
<版本输出>/offline_logs/<task-id>.log
```

日志使用 UTF-8 编码，记录输入目录、输出目录、可读命令，以及带 `[stdout]`、`[stderr]`
来源标记的外部工具输出。同一任务隔离失败 CSV 后重试时，继续追加到同一个日志文件，并以
“尝试 N”分隔各次执行。日志创建失败、进程启动失败等明确错误会保留在任务失败原因中。

默认终端显示聚合进度和任务状态，并在摘要后额外列出每个子进程日志路径；`-v/--verbose`
改为显示逐任务诊断，包括返回码、计数、错误等，不重复列出日志清单。两种模式都不显示
外部命令、`log_tail`、stdout 或 stderr；完整子进程输出应到上述日志中查看。

再次在同一版本输出目录启动新一轮跑库时，会先清理上一轮的 `offline_logs`，避免混入旧日志；
`--no-run` 跳过外部算法，也不执行本轮日志清理。成功合并后的日志会继续保留。

### 输入预检

实际跑库前会递归扫描输入目录中的 `.csv` 文件（扩展名不区分大小写），校验数据区的
字段数和 int32 值。CSV 表头展开后的列数和顺序必须与 `rules/chip/<chip>.yaml` 展开后的列定义一致；
除完整 `REF_RESULT0`～`REF_RESULT15` 对应位置外，其他列名必须完全一致。完整 REF 对应的
这 16 个位置允许使用任意非空列名；仅允许首列表头带 UTF-8 BOM，不会忽略大小写或额外空格。

默认保留全部原文件。输出目录中的 `offline_inputs.json` 记录每个文件的相对路径、原始
SHA-256、accepted 或 rejected 状态和原因。通过 `--preflight` 可单独生成清单，无需算法工具。
存在拒收项时命令返回非零状态，合规文件仍可运行。仅显式指定 `--quarantine` 时才将
不合规文件移动到输入目录同级的
`<输入目录名>_mv`，并保留原相对目录。例如：

```text
test1/lzh/sample/sample.csv -> test1_mv/lzh/sample/sample.csv
```

备份位置已有同名文件时会追加 `_1`、`_2` 等序号，不会覆盖已有文件。移动失败或过滤后
没有合规 CSV 时不会启动离线工具。多版本跑库只预检一次；`--no-run` 不执行预检，也不会
改变输入目录。

整理、PSD 和准确度统计阶段使用进度条；未找到 PSD 或 `.vshb` 有效结果时输出 WARN，不中断后续流程。
算法等级为 `medium`/`med` 或 `basic` 时，PSD 默认绘制 `PPG + ACCRMS`；其他等级默认绘制
`PPG + ACCX/ACCY/ACCZ`。

准确度阈值默认使用 `5,10,15`。默认 strict 模式按 `abs(error) < threshold` 计入；指定
`--accuracy-inclusive` 后按 `abs(error) <= threshold` 计入。该配置同时作用于
`accuracy_report.csv` 和 PSD 图顶部指标。

每个 VSHB 的 `polar`、`offline`、`online`、`comp` 列按同一口径预处理：没有任意一个
finite 且非 `0` 值的列被禁用，不参与边界、比较、分类汇总或 `TOTAL`。剩余全部启用列共同
确定首尾共享边界，即首个和最后一个“所有启用列均为 finite 且非 `0`”的行；所有列使用
同一切片。切片中间的 `0` 保留并参与正常误差计算，`NaN`/`Inf` 仅在各比较对象成对计算
时过滤。

Polar 启用时，分别为所有启用的 Offline、Online、Comp 计算 `vs Polar`；Polar 禁用时，
只有 Online 和 Offline 均启用才回退为 `Online vs Offline`，不再生成其他比较。每个比较
对象使用自己的 `samples` 对分类平均、`TOTAL` 和报告指标加权，缺失的比较不会以零值补入。
报告在 Polar 启用时写入 `reference=polar`，回退时写入 `reference=offline`。带表头的
`.vshb` 依次识别 `comp_hr`、`cmp_hr`、`comp` 列；无表头旧格式使用 `polar` 后一列。

PSD 图顶部按相同条件显示 `Offline vs Polar`、`Online vs Polar`、`Comp vs Polar`，或回退
后的 `Online vs Offline`，并按指标行数动态增加标题留白。Comp 启用时，PPG 子图使用亮青色
`#00E5FF` 虚线叠加 comp 曲线；该曲线不依赖 Polar 是否启用。图例固定在 PPG 子图右上角，
允许遮挡部分曲线或 PSD 内容。

## 多版本跑库

只要命令能解析出算法版本，结果都会写入 `<output>/<version>/` 子目录；单版本和多版本使用
相同目录格式，避免不同算法结果互相覆盖。每个版本子目录内仍会生成自己的 `数据整理/`、
`psd_bmpfile/` 和 `accuracy_report.csv`。

offline 绘制每个 VSHB 时只渲染一次，并保存两份相同 PNG：一份集中写入
`<版本输出>/psd_bmpfile/`，另一份写入对应 VSHB 所在的 `数据整理/` 子目录。例如：

```text
<版本输出>/psd_bmpfile/sample.png
<版本输出>/数据整理/场景A/sample.png
```

多版本准确度会额外汇总到：

```text
<output>/accuracy_report_all_versions.csv
```

汇总表在每个单版本准确度报告前插入 `version` 列，只拼接各版本的明细、分类平均和 `TOTAL`
行，不额外计算跨版本平均。

## 子任务目录与日志

当输入目录包含一级子目录时，`offline` 会把每个可处理子目录作为独立任务运行。任务目录名保留
Unicode 字母和数字；空格、`&`、括号等特殊字符会压缩为下划线，任务编号仍会作为前缀避免重名。
因此包含中文和 `&` 的输入路径可以作为完整参数传递给离线工具，不会被 Windows Shell 拆分。

每个版本输出目录都会保存任务日志：

```text
<output>/<version>/offline_logs/<任务ID>.log
```

日志以 UTF-8 记录输入目录、输出目录、实际命令以及外部算法的 stdout/stderr。失败后重试会追加到
同一个日志文件，并通过尝试次数分隔。命令行默认只显示进度和任务结果摘要，不逐行显示外部算法输出；
失败摘要会给出对应日志路径。成功合并任务结果后会清理 `.offline_tasks/`，但会保留 `offline_logs/`；
新一轮同版本跑库开始前会清理该版本已有的日志和其他可再生产物。

`--version`、`--versions`、`--all-versions` 互斥。多版本 `--no-run` 会要求
`<output>/<version>/` 已存在，然后分别整理、绘图和统计已有结果。未指定芯片的单版本
`--no-run` 无法解析算法版本，仍直接使用 `-o/--output` 目录。

## 版本与参数配置

离线工具路径通过 `config/cfg` 命令管理：

```bash
ghealth_tool cfg --offline-path /path/to/offline_algorithm_tools
ghealth_tool cfg --offline-scan
ghealth_tool cfg --offline-default gh3220=V4300_GH_HR_exc_pv_v2.0.3.0
```

不同版本的参数顺序可在用户配置 `offline_cmd` 中按 `芯片 + 算法版本` 配置，也可在
`TEE_Algorithm.exe` 同目录放置 `cmd_setting.yaml`：

```yaml
cmd_arg:
  - start_idx
  - end_idx
  - input_dir
  - output_dir
  - csv
  - hba_fs
  - scene_en
  - ch_num
cmd_default:
  start_idx: 0
  end_idx: -1
  csv: csv
  scene_en: 0
```

本地文件存在时会整份替换该版本的全局参数配置，而不是逐字段合并。文件无法解析、
`cmd_arg` 不是非空列表或 `cmd_default` 不是对象时立即停止跑库。配置优先级为：本地
`cmd_setting.yaml`、全局版本配置、芯片级配置、内置命令格式；命令行显式参数始终覆盖
配置中的默认值。
`accx`、`ppg_ch0`、`polar` 等列号变量会从 `rules/chip/<chip>.yaml` 自动推导。

### PPG 通道映射

offline 最多支持 `ppg_ch0` 到 `ppg_ch31`。只有当前算法版本最终生效的 `cmd_arg` 中明确
写出的 PPG 变量才参与映射；`{ppg_ch0}` 与 `ppg_ch0` 等价，`cmd_default` 中的同名字段
不构成声明。最终模板仍遵循本地 `cmd_setting.yaml`、全局版本配置、芯片级配置的现有
优先级。

默认情况下，已声明通道与自动识别出的原始 PPG 通道一一对应：

```text
ppg_chN = detected_channels[N]
```

使用 `--ppg-offset 4` 后，所有已声明通道统一后移：

```text
ppg_chN = detected_channels[N + 4]
```

稀疏声明仍按通道编号计算。例如模板只声明 `ppg_ch0` 和 `ppg_ch4`，偏移为 `2` 时，
两者分别使用识别通道 `2` 和 `6`。偏移后找不到对应通道会在输入预检前停止，CSV 不会
因此被移动。

`--ppg-map` 可以覆盖单个已声明通道，右侧既可写芯片规则展开后的精确列名，也可写源
CSV 的 0-based 绝对列索引。单通道覆盖在固定偏移之后生效；同一通道重复设置时，最后
一次生效：

```bash
ghealth_tool offline -i data/ -c gh3220 --ppg-offset 4 \
  --ppg-map ppg_ch0=CH4 --ppg-map ppg_ch3=12
```

如果 `cmd_arg` 没有声明 `ppg_ch3`，上例中的第二个设置会被忽略并输出 WARN，右侧内容
不会继续解析。多版本跑库按每个版本最终生效的 `cmd_arg` 分别处理，因此同一设置可能
只在部分版本生效。没有有效 `cmd_arg` 的旧内置 GH3036 命令继续使用原有四通道参数；
新映射参数对它不生效并输出 WARN。`--ch-num` 不决定声明集合，`--no-run` 不解析这些
跑库参数。

## 失败与恢复

- `--version`、`--versions`、`--all-versions` 互斥；组合使用会立即退出。
- 找不到算法版本、可执行文件或合规输入 CSV 时不会启动外部工具。
- 外部工具返回非零状态但结果文件完整时，命令等待输出稳定后以警告继续整理；没有完整
  结果时记录失败。
- 默认报告失败路径并停止该任务。启用 `--quarantine` 时，从最后日志定位失败 CSV，将它移动到同级
  `<输入目录名>_mv` 并保留相对路径，然后把该子目录任务重新放到队列尾部。连续遇到
  不同失败文件时可继续隔离和重试；再次定位到同一个失败文件、日志无法定位 CSV、文件
  已不存在或隔离后没有剩余 CSV 时停止重试该任务。其他子目录任务仍会继续执行。
- 超时后可增加 `--timeout` 重试；已有完整结果可使用 `--no-run` 跳过外部工具。
- 本地 `cmd_setting.yaml` 结构错误会停止对应版本，避免用错误参数调用算法。

## 示例

```bash
# 查看可用版本
ghealth_tool offline --list

# 基本跑库
ghealth_tool offline -i data/ -c gh3220

# 指定版本并覆盖金标列
ghealth_tool offline -i data/ -c gh3220 --version V4200_GH_HR_exc_pv_v1.0.1.0 --ref-col 18

# 指定多个版本并生成汇总准确度
ghealth_tool offline -i data/ -c gh3300 --versions GH_HR_exc_pv_v1.1.4.0,GH_HR_med_pv_v1.0.2.0_final

# 已声明PPG通道统一偏移，并单独覆盖一个通道
ghealth_tool offline -i data/ -c gh3220 --ppg-offset 4 --ppg-map ppg_ch0=CH4

# 运行当前芯片已配置的全部版本
ghealth_tool offline -i data/ -c gh3300 --all-versions

# 仅整理已有结果
ghealth_tool offline -i data/ -c gh3220 --no-run

# 跳过绘图和准确度统计
ghealth_tool offline -i data/ -c gh3036 --no-plot --no-accuracy
```


## SpO2 TEE 工具

```powershell
ghealth_tool offline --tool-root "工具目录" --list
ghealth_tool offline --tool-root "工具目录" -i "转换结果" -o "参数预览" --all-versions --dry-run
ghealth_tool offline --tool-root "工具目录" -i "转换结果" -o "跑库输出" --version <配置文件名>
```

根据 `goodix_spo2_config*_v数字.c` 发现版本，可指定完整文件名、配置名或唯一版本后缀。
每个版本使用新的独立输出目录。多套工具共存时优先匹配配置所在目录及最近上级目录中的文件，再匹配同版本后缀。仍有多个候选时指定 `--tee-exe`、`--tee-net`、`--tee-debug`。
前四项为程序、输入、输出和网络文件。随后依次读取调试文件及各版本 C 文件中 `external_cfg` 的标量字段，保留文件顺序，末项可省略逗号。总数按各版文件计算，例如 35 + 28 个字段对应 67 项，35 + 33 对应 72 项。
默认 `--tee-raw` 采用文件值，`--tee-ui` 对存在的字段启用历史界面覆盖。`--tee-set 字段名=值` 或 `--tee-set 序号=值`
可以重复指定，序号从 0 开始，允许修改第 4 项至 `argc - 1`。跨版本建议优先使用字段名。移除 `--dry-run` 后执行工具，使用
`--timeout` 限制每个版本耗时。`tee.json` 记录字段顺序、总数、参数、文件摘要、退出状态、结果与 sta 文件数量，
`tee.log` 保存工具输出。工具报告的参数数目与配置不一致、非零退出码或缺少结果 CSV 会标记失败。

## SpO2 图表

```powershell
ghealth_tool offline --spo2-charts -i sample_result.csv -o charts --signal-path sample_signal_ch0.csv --calibration config.c --skin-column skin --exposure-column exposure --exposure-bin 0 --exposure-bin 20 --exposure-bin 100
```

输入单个结果文件并使用新输出目录。指定信号文件后绘制血氧、红光与红外 PI、三轴 ACC。
标定六联图及 `levels.csv` 按分组输出，`groups.csv` 记录分组及系数来源。曝光边界严格递增，
首区间包含左端点，其余区间左开右闭。net 使用 `chl0_netrvalue` 和 `chl0_netspo2`，
td 使用 `chl0_tdrvalue` 和外部配置中的二次曲线。第二分支需显式传入
`--curve-branch b --confirm-branch`。缺少有效系数或未确认第二分支时，保留 td 比值统计，
误差样本数为零。命中率按有效误差样本计算，以 0～1 表示。

TEE 各版本使用独立的临时输入副本。tee.json 的 argv 记录规划参数，executed_argv
记录实际调用，inputs、config_sha256、net_sha256 和 exe_sha256 记录来源。
sta_sections 按相对路径和分节保留原始汇总行，避免将不同版本、不同分箱表混为一项。


### TEE 的采样率核对

TEE 模式从 CSV 前两行识别 `TimeStamp`，有 `FRAME_ID` 时优先使用连续帧间隔。多频率分目录运行，按版本分别核对
`raw_fs`。检测值与参数不符、频率冲突或无法表示时，仅暂停该组，原因见 `tee.json`。先核对库支持范围，
再使用 `--dry-run --tee-set raw_fs=50` 预览已确认的 50 Hz 数据。清单分别保留原配置、计划值、实际命令与产物，
预览或失败时 `run_hz` 留空。没有采样依据时不能把默认值当成实测值。
