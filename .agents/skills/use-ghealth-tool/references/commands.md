# 命令选择与参数边界

先运行 `ghealth_tool <命令> --help` 核对当前版本。仓库中的完整说明位于
`docs/cmd_<命令>.md`，本文只保留 AI 选择命令时需要的差异与风险。

## 命令矩阵

| 命令 | 输入 | 输出 | 关键选择 |
|---|---|---|---|
| `parse` (`p`) | 日志文件/目录 | CSV | 必须用 `--rule` 解析；芯片输出由规则内 `chip/target_chip` 决定 |
| `plot` (`pl`) | CSV 或离线目录 | 图片 | `--type time|freq|ac|fft|stft|psd|both`；PSD 输入必须是目录，保存时加 `--no-show` |
| `classify` (`cls`) | CSV 文件/目录 | 分类目录 | 默认 `--copy`；`--move`、`--symlink` 改变落盘方式 |
| `convert` (`cv`) | CSV 文件/目录 | CSV | 正常转换需 `--rule`；`--init-rule` 生成模板；可 `--merge`、`--split` |
| `info` (`i`) | CSV/YAML | 终端信息 | 用 `--stats`、`--schema`、`--preview` 预检输入 |
| `validate` (`val`) | YAML | 验证状态 | 类型由路径推断；不等同于真实数据验证 |
| `split` | CSV 文件/目录 | 多个 CSV | 按列值、行数或时间三种方式 |
| `process` | CSV 目录 | 处理后 CSV | `--split` 按 `FRAME_ID` 拆分；支持 `--pattern`、`--filter`、`--workers` |
| `factory` (`snr`, `fac`) | CSV 文件/目录 | 指标表/CSV | chip/rule 提供列和 ADC 参数，CLI 可覆盖增益、电流、时长 |
| `config` (`cfg`) | 配置选项 | 用户配置 | 初始化规则、扫描离线版本、设置默认版本 |
| `evaluate` (`eval`) | 结果目录 | 评估报告 | `--type hr|spo2`；列索引为 1-based 且优先于列名 |
| `offline` | 芯片 CSV 目录 | 版本结果、PSD、准确度 | 默认不移动源文件，仅显式 --quarantine 隔离不合规输入；支持多版本和 `--no-run` |
| `check` (`chk`) | 普通检查为 CSV/目录，分拣为 `.csv`/`.xlsx` 报告 | 检查报告/分拣目录 | 普通检查需 `-i`；可用 `-r` 复用 check YAML；`--sort` 需 `--sort-output`，未给 `--report` 时按输入目录推导报告 |
| `analyze` (`ana`) | CSV/目录或 offline 结果 | 诊断报告和证据图 | `--focus` 强制深度分析；`--report markdown|pptx|all`；可复用 `--check-report`/`--offline-result`/`--figure-dir` |

## 高影响参数

- `parse --chip`：当前不能提供解析正则，也不会覆盖 `--rule` 内的目标芯片；不要单独使用。
- `parse --dry-run`：只加载和打印规则，不读取日志或证明正则能匹配。
- `classify --move`：移动源文件。默认使用 `--copy`。
- `check --sort`：只读取已有 `.csv`/`.xlsx` 报告并复制源文件到正常/异常目录；`-i` 指定源 CSV 根目录，报告相对路径以它为准。该操作会保留源文件且不覆盖目标文件。
- 帮助包含 `--metric` 才传 hr 或 spo2。核对摘要执行数、质量和待复审数。血氧金标质量暂不评价，心率候选未经人工确认不得剔除。
- `check -r/--rule`：加载 check 规则；规则可声明 chip、时间戳/金标/准确度列和检查策略，不能声明输入输出路径、sort、report、workers 或 verbose。
- check 的准确度策略写在 check YAML 的 `accuracy` 块中；当前 CLI help 不提供 `--accuracy`、`--accuracy-min` 或 `--online-comp-gap` 选项，不要把它们写入命令。
- `offline --version`、`--versions`、`--all-versions`：互斥。
- `offline --no-run`：只处理已有结果，不运行输入预检和外部算法。
- `offline --no-plot`、`--no-accuracy`：分别跳过耗时阶段。
- `convert --merge`：把目录输入合并为一个输出；先确认输出路径为文件。
- `plot --type psd`：普通绘图参数多数不生效，使用 `--psd-acc axis|rms` 选择 ACC 图组。
- `check --acc-axis`：把单轴静止/循环异常也计入结果，可能提高失败数量。

## 参数优先级

CLI 显式参数通常覆盖规则或配置默认值。芯片结构来自 `--chip`，转换/绘图也可通过
`--rule` 指定格式。无法确认优先级时读取命令实现和对应文档，不组合两个来源猜测结果。
### 高频命令模板

```bash
# 预检 CSV；目录任务先用一个文件替换 input.csv
ghealth_tool info input.csv --schema --preview 5
ghealth_tool validate rules/parse/custom.yaml

# 保存绘图而不弹窗；目录任务可加 --filter 和 --workers
ghealth_tool plot -i input.csv -o plots --type both --no-show

# 先生成 check XLSX，再单独分拣；--sort 只读取已有报告，不会重新检查
ghealth_tool check -i data/ -o reports/check_report.xlsx
ghealth_tool check -i data/ --sort --report reports/check_report.xlsx --sort-output sorted/
```

分拣模式下 `-i/--input` 是源 CSV 根目录；省略时使用报告所在目录。报告中的相对路径始终以
该源根目录为准；报告放在数据目录外时必须显式指定 `-i`。执行前核对报告与输入摘要。

### analyze 快速复用

`analyze` 支持 `--check-report`、`--offline-result` 和可重复的 `--figure-dir`，用于在
CSV 与跑库目录分离时直接生成报告；`--resume` 复用 `analysis_state.json` 中的完成阶段，
`--restart` 清理分析工作区后重跑。

### check XLSX 报告验证流程

`check -o/--output` 后缀为 `.xlsx` 时生成多工作表工作簿和同名 _summary.json，不生成 CSV 报告。
验证流程：

- 用 openpyxl 检查工作表名称与顺序：`总表`、`分类说明`、按异常优先级排列的异常分类表
  （仅实际命中的分类）、最后一张 `精简总表`。
- 检查总表行数与输入文件数一致（每文件一行）；精简总表为 WARNING/FAIL
  通道长表，行数按命中检查项与通道变化（可与总表行数不同）。
- 确认输出同目录没有 `check_report.csv` / `check_report_compact.csv` 报告文件。

用于 `--sort` 时，XLSX 只读取名为 `总表` 的工作表第 1 行中文表头，且与 CSV 使用相同的分类规则。
