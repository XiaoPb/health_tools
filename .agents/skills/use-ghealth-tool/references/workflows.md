# 端到端工作流

命令中的路径和芯片仅为模板。执行前使用真实输入、输出和规则替换，并运行当前命令帮助。

## 日志到检查与绘图

```bash
ghealth_tool validate custom_rules/parse/custom.yaml
ghealth_tool parse -i raw.log -o parsed.csv -r custom_rules/parse/custom.yaml
ghealth_tool check -i parsed.csv -c gh3220 -o check_report.csv
ghealth_tool plot -i parsed.csv -o plots/ -c gh3220 --type both --no-show
```

parse 规则必须包含 `target_chip: gh3220`，且解析列名与 chip 列名一致。验证：解析 CSV
非空，表头符合 chip 规则；检查报告存在；图像数量与输入文件相符。

## 陌生 CSV 转标准芯片格式

```bash
ghealth_tool info input.csv --schema --preview 5
ghealth_tool convert --init-rule -i input.csv -c gh3036 -o custom_rules/convert/vendor.yaml
ghealth_tool validate custom_rules/convert/vendor.yaml
ghealth_tool convert -i input.csv -o converted.csv -r custom_rules/convert/vendor.yaml -v
ghealth_tool check -i converted.csv -c gh3036
```

先编辑生成规则中的列映射。验证输出列顺序、参考列有效值以及
`extra_source_align_errors.csv` 是否出现。

## 检查并分拣

```bash
ghealth_tool validate custom_rules/check/custom.yaml
ghealth_tool check -i data/ -r custom_rules/check/custom.yaml -o reports/check_report.xlsx
ghealth_tool check -i data/ --sort --report reports/check_report.xlsx --sort-output sorted/
```

先用 `validate` 检查 check YAML，再执行 `check -r`。确认规则中的 `chip`、时间戳列以及
`accuracy.ref_column`、`accuracy.online_column`、`accuracy.comp_column` 与真实 CSV 表头一致；
显式 `-c/--chip` 覆盖规则芯片。准确度统计按共同有效边界计算，Comp 列全为 0 时跳过
Comp vs Ref，不把它计作低准确度。
先完成上一条 check 命令生成 `reports/check_report.xlsx`，再执行第二条命令；`--sort` 只读取既有
`.csv` 或 `.xlsx` 报告并移动源文件，不会在同一次调用中重新检查。分拣时 `-i/--input` 是源 CSV
根目录，报告中的 `文件相对路径` 以它为根；省略 `-i` 时使用报告所在目录。报告放在数据根目录外时
必须显式指定 `-i`。分拣会移动源文件且不会覆盖目标，执行前确认报告路径和相对路径指向正确数据。

启用准确度与标定示例（策略写在 check YAML，不写成 CLI 选项）：

```bash
ghealth_tool validate custom_rules/check/custom.yaml
ghealth_tool check -i data/ -r custom_rules/check/custom.yaml -o data/check_report.csv
```

check 规则中的 `accuracy` 块声明列、指标、阈值和 `marks`；当前 `check --help` 没有
`--accuracy`、`--accuracy-min`、`--online-comp-gap`，不要复制旧版本命令。

## 分类与评估

```bash
ghealth_tool classify -i data/ -o classified/ -r spo2_posture.yaml --copy --report
ghealth_tool evaluate -i classified/ -o evaluation/ --type spo2 --rule evaluate_spo2.yaml
```

验证未分类文件数量、分类目录结构、参考/预测列缺失原因和准确度汇总的 TOTAL 行。

## 分割与批处理

```bash
# 按帧列拆分
ghealth_tool split -i data/input.csv -o split/ --by-column FRAME_ID

# 按固定行数或时间拆分（二选一）
ghealth_tool split -i data/input.csv -o split/ --by-size 1000
ghealth_tool split -i data/input.csv -o split/ --by-time 60 --time-column TimeStamp

# 批量处理；需要按帧输出时显式加 --split
ghealth_tool process -i data/ -o processed/ -c gh3220 --workers 4 -v
ghealth_tool process -i data/ -o processed_by_frame/ -c gh3220 --split
```

检查输出文件数量、命名和跳过原因；`split` 与 `process` 都不会替代规则或芯片格式验证。

## 产测

```bash
ghealth_tool factory -i factory_data/ -c gh3036_evk -o factory_metrics.csv -v
```

若 chip 规则没有增益或灯电流提取信息，显式提供 `--gain`、`--current`。检查有效通道和
每项最短时长，不把“无有效通道”当作成功。

## 离线多版本跑库

```bash
ghealth_tool config --offline-path /path/to/offline_algorithm_tools
ghealth_tool offline --list --chip gh3220
ghealth_tool offline -i data/ -c gh3220 --versions version_a,version_b -v
```

运行前确认：输入表头严格符合 chip 规则、同级 `<input>_mv` 可以接收不合规文件、两个
版本的 `cmd_setting.yaml` 参数顺序正确。验证每个版本目录中的整理结果、PSD 和
`accuracy_report.csv`，以及根目录 `accuracy_report_all_versions.csv`。

已有结果可使用：

```bash
ghealth_tool offline -i data/ -o existing_result/ -c gh3220 \
  --versions version_a,version_b --no-run
```

`--no-run` 不检查或移动输入 CSV，也不调用外部算法。

## 自动分析

```bash
ghealth_tool analyze -i data/ -o analysis/ --type hr --report all --focus "动态/**/*.csv"
```

分析命令先运行检查和准确度阶段。`--focus` 命中的文件即使正常也会继续深度分析；证据不足时才在输出工作区副本上升级离线 PSD。结果目录也可以直接作为输入。验证 `analysis_summary.json`、`file_diagnosis.csv`、证据图和报告中的结论、证据及跳过原因。

基础问题以 `check` 的 FAIL 为准，准确度指标优先合并 `evaluate` 明细。证据图统一复用 `plot`：心率原始证据使用 time/ac，血氧默认使用 ac，离线时频图使用 psd。无法归因或不确定应附哪张图时，心率优先附 `plot psd` 产物；显式禁用离线时确认报告记录了未执行原因。汇总应分别展示 `Online vs Polar`、`Offline vs Polar` 的 MAE 和 ±5/±10/±15 bpm 占比；Comp 非零有效时才显示 `Comp vs Polar`。异常原始归类可与准确度表拆页，普通正常文件不堆叠证据图。

PI 计算时把 `CH*` 视为 Rawdata：`CH*`/`Rawdata*` 先减 chip 的 `adc_offset`，`Ipd*` 已是 pA，不能减偏置。SpO2 只分析静止测试，并以最低有效光学通道 PI 判断低灌注。

Polar 可能只在局部异常。局部越界、跳变等样本应从准确度中隔离，继续全局分析并同时保留原结论、关键图和独立 Polar 人工复审警告；不能把 Polar 警告当作算法或原始数据错误原因。只有 Polar 全局不可用或有效比例不足时才停止参考归因。

心率场景诊断可用 `--activity rest|walk|run|cycle|strength|interval|recovery` 明确活动。佩戴松/紧结论必须有至少两个独立证据；算法锁频、牵引、谐波、跳变、上升/恢复滞后和输出平台化只陈述可能机制，不提供算法优化措施。报告属于工程诊断，不作临床判断。
### 已跑库数据生成报告

先准备摘选 CSV 和 check 报告，再将跑库目录、PNG 目录通过 `analyze` 参数传入：

```bash
ghealth_tool analyze -i fail_category -o report \
  --check-report fail_category/check_report.csv \
  --offline-result data_gh3036_offline/01-10 \
  --figure-dir data_gh3036_offline/01-10/plots \
  --report pptx --no-offline --resume
```
