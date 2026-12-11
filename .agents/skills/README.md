# GHealth Tools Skills

本目录包含用于特定分析任务的 skills。每个 skill 都是一个完整的工作流，包含脚本、配置和元数据。

## 可用 Skills

| Skill | 说明 | 芯片 | 版本 | 元数据 |
|-------|------|------|------|--------|
| spo2-pipeline | 血氧（SpO2）离线跑库完整流程 | GH3036 / GH3220 | v2.0.0 | [skill.yaml](spo2-pipeline/skill.yaml) |
| hr-pipeline | 心率（HR）离线跑库完整流程 | GH3220 | v2.0.0 | [skill.yaml](hr-pipeline/skill.yaml) |
| use-ghealth-tool | GHealth Tools 使用指导（供 AI Agent 读取） | — | — | [SKILL.md](use-ghealth-tool/SKILL.md) |

完整清单与依赖声明见 [skill-manifest.yaml](skill-manifest.yaml)。

## 安装

### AI Agent 安装（推荐）

如果通过 AI Agent 使用，Agent 会自动处理安装。

### 手动安装

```bash
# 1. 确保已安装核心库（版本要求见各 skill 的 skill.yaml）
pip install -e .

# 2. 进入 skill 目录
cd .agents/skills/spo2-pipeline

# 3. 运行安装脚本
./install.sh  # Linux/macOS
.\install.ps1  # Windows

# 4. 验证
python scripts/spo2_pipeline.py --help
```

## 使用

每个 skill 都支持 YAML 配置文件：

```bash
# 1. 复制示例配置
cd spo2-pipeline
cp configs/pipeline_example.yaml my_project.yaml

# 2. 编辑配置
vim my_project.yaml

# 3. 运行
python scripts/spo2_pipeline.py --config my_project.yaml
```

## 依赖

各 skill 对核心库的最低版本要求记录在 `skill.yaml` 与 `skill-manifest.yaml` 的
`requires.ghealth_tools` 字段中。安装时请以这些声明为准：

```bash
pip install -e .   # 源码开发
# 或
pip install ghealth-tools   # 从 PyPI 安装
```

## 入口脚本

| Skill | 入口脚本 |
|-------|----------|
| spo2-pipeline | `spo2-pipeline/scripts/spo2_pipeline.py` |
| hr-pipeline | `hr-pipeline/scripts/hr_pipeline.py` |

## 贡献新 Skill

新增 skill 时需要：

1. 在 `.agents/skills/<skill-id>/` 下提供 `skill.yaml`、`scripts/`、`configs/` 与安装脚本；
2. 在 `.agents/skills/skill-manifest.yaml` 中登记该 skill；
3. 更新本文件的「可用 Skills」表格。
