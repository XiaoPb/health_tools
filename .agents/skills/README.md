# GHealth Tools Skills

本目录包含用于特定分析任务的 skills。每个 skill 都是一个完整的工作流，包含脚本、配置和文档。

## 可用 Skills

### 1. spo2-pipeline

血氧（SpO2）离线跑库完整流程。

- **版本**：v2.0.0
- **芯片**：GH3036 / GH3220
- **文档**：[SKILL.md](spo2-pipeline/SKILL.md)
- **快速开始**：[QUICKSTART.md](spo2-pipeline/QUICKSTART.md)

### 2. hr-pipeline

心率（HR）离线跑库完整流程。

- **版本**：v2.0.0
- **芯片**：GH3220
- **文档**：[SKILL.md](hr-pipeline/SKILL.md)
- **快速开始**：[QUICKSTART.md](hr-pipeline/QUICKSTART.md)

## 安装

### AI Agent 安装（推荐）

如果通过 AI Agent 使用，Agent 会自动处理安装。

### 手动安装

```bash
# 1. 确保已安装核心库
pip install ghealth-tools>=1.5.0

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

所有 skills 都依赖核心库 `ghealth-tools >= 1.5.0`：

```bash
pip install ghealth-tools>=1.5.0
```

## 版本兼容性

| Skill | 最低核心库版本 | 推荐核心库版本 |
|-------|-------------|-------------|
| spo2-pipeline v2.0.0 | 1.5.0 | 1.5.x |
| hr-pipeline v2.0.0 | 1.5.0 | 1.5.x |

## 贡献新 Skill

参见 [Skills 开发指南](../../docs/skills_development.md)。
