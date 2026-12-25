# 共用前置检查 preflight

```bash
ghealth_tool preflight -i contract.json -o review
```

Python 入口为 `health_tools.api.run_preflight(contract, output, executor=None, resume=False)`。
文件路径以合同所在目录为基准。每个测试和指标组合独立，检查失败、部分完成或复现不通过时 CLI 返回非零。
缺少起止记录时只能确认局部连续。普通诊断可继续，缺少参考不会阻止输出统计或复现。以下为无金标示例。

```json
{"tests":[{"test_id":"A","metric":"spo2","file":"sample.csv","skiprows":1,
"prediction":"ALGO_RESULT5","invalid_codes":[0],"session":{"max_gap":60}}]}
```

- `session` 接受 [sessionize](cmd_sessionize.md) 的分段参数，使用下划线拼写。逐拍表未提供原始帧或时间时将相应列设为 null，不能据此判定原始数据完整。
- 可选 `bounds` 包含 source、first_frame、last_frame、count、first_time、last_time。以采集记录核实，不能用接收行数自行证明。
- 配对需提供 subject、device（配对设备标识）、origin、unit、time_unit、time_column、prediction，在 reference 中重复提供相同身份及 test_id，另填 column、time_column、time_unit、delay_ms、drift_ppm、tolerance_ms、invalid_codes。省略 file 使用同表。时间单位支持 s、ms、us。非零延迟或漂移需 clock_source。时间减去延迟再除以漂移比例，不插值。重复、歧义、无效和未匹配行不计误差。明细行号从首条数据起计 1。
- 同配置复现只在提供 alignment 时运行。actual 与 target 需要分别填写 source、chip、version、build、channels（启用列到光色或逻辑角色的映射）、scene_switches、format、sample_rate、samples_per_frame、time_base、cadence、invalid_codes、initialization、parameters、input_order（完整表头）、online_source（在线值列）。cadence 的整数 start、stop、step 枚举预期键，含起点不含终点。来源须由调用方核实。
- alignment.online 指定 key、value 列。复用时 alignment.offline 提供 file、key、value 以及 provenance，其中 source 标明来源，target 复制实际跑库配置，input_hash、output_hash 为文件 SHA-256。API 也可传执行器，接收原始数据副本及目标配置，返回 (键, 值, 行号) 序列。没有执行器或已核实产物时暂停复现。不会自行搜索时延或启动未知程序。
- alignment.comparison 可指定 delay 和 delay_source。离线键减去固定延迟与在线配对。HR、SpO2、PPI、RRI 容差为 1，单位依次为 bpm、百分点、ms、ms。其他指标必须指定 unit 和 tolerance。详见 [可运行测试](../tests/test_preflight.py)。
- preflight.json 给出分支状态和判定，segments.csv、reference_mapping.csv、alignment.csv 保留分段、参考和复现证据。manifest.json 记录版本、输入和产物哈希与分母。仅当整批执行完整、合同与文件哈希均一致时可用 `--resume` 复用，其他情况使用新目录。失败的业务判定仍为失败。

输入选项为 `-i/--input`，输出选项为 `-o/--output`。

## 按需试转

可选 conversion 包含 chip、rule、confirmed 和 source_hash。表头与目标芯片列序一致时直接复用。
其他输入只有在显式确认、原始文件哈希一致且来源列可核实时才执行内存试转，输出行映射和目标摘要。
REF 映射需完整核实同表参考。跨文件对齐须先用 [convert 工作流](cmd_convert.md) 单独检查。
缺少证据时只暂停依赖该映射的分支。试转本身不授予复现资格。

## 完整性和分段证据

使用 actual.channels 指定列到 green、red、ir 或 ppg 的映射。signal.full_scale 和
signal.offset 以原始码为单位，signal.acc 指定三轴列，signal.sampling 指定与分析规则相同的
单位、同步和校准项。未提供校准时不判定静止。session_tolerance 指定相邻采样间隔
与协议值允许的偏差，单位与时间列相同，默认 0。reference.freeze_ms 为可选的参考冻结判据，
未设置时仅统计重复值。完整性区分 complete、incomplete_continuous、discontinuous 和
unverified。segment_diagnosis.csv 保留窗口、通道、滤波和削顶区间。缺少参考仍可生成这些证据。

### 核对映射

在单项测试中加入以下字段。keys 必须唯一且两表原顺序相同。expected 来自通道定义，
actual 来自运行时规则。只有目标值和实际读取列吻合且与预期列不同时，才标为 confirmed_wrong_column。
缺少来源、身份不符或无法对齐时暂停该项。mapping_check.csv 记录首个差异、持续行数及对照值。
行号从 0 开始，结束位置不包含在内。

```json
{"mapping_check":{"file":"converted.csv","test_id":"A","source":"运行日志与规则核对",
"keys":["FRAME_ID"],"columns":[{"expected":"ir","actual":"other","target":"Ipd1","scale":1}]}}
```

### 将 HRV 事件与原波关联

将 wave_events.file 指向 hrv_events.csv。record 为其中的记录名，test_id 与当前测试一致。
time_ms 指定原波毫秒时间列，green 指定绿光通道。提供 sample_rate、clock_source、
tolerance_ms 以及可选的 delay_ms、acc 和 sampling。输出 wave_events.csv 记录原始事件号、
时间、对应峰、时差、运动状态及未配对原因。仅在同一连续段且容差内唯一匹配时采用，重复峰不计有效配对。
