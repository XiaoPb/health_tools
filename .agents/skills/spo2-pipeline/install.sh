#!/bin/bash
# SPO2 Pipeline Skill 安装脚本

set -e

echo "=== SPO2 Pipeline Skill 安装 ==="

# 检查 Python 版本
PYTHON_VERSION=$(python3 --version 2>&1 | awk '{print $2}')
echo "检测到 Python 版本: $PYTHON_VERSION"

if ! python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"; then
    echo "错误: 需要 Python 3.10 或更高版本"
    exit 1
fi

# 检查 ghealth_tools
echo "检查 ghealth_tools..."
if ! python3 -c "import health_tools" 2>/dev/null; then
    echo "错误: 未安装 ghealth-tools"
    echo "请先运行: pip install ghealth-tools>=1.5.0"
    exit 1
fi

GHEALTH_VERSION=$(python3 -c "import health_tools; print(health_tools.__version__)")
echo "ghealth-tools 版本: $GHEALTH_VERSION"

# 检查可选依赖
echo "检查可选依赖..."
if ! python3 -c "import matplotlib" 2>/dev/null; then
    echo "警告: matplotlib 未安装，绘图功能将不可用"
    echo "可选安装: pip install matplotlib"
fi

echo ""
echo "✓ SPO2 Pipeline Skill 安装完成！"
echo ""
echo "快速开始:"
echo "  python scripts/spo2_pipeline.py --help"
echo "  python scripts/spo2_pipeline.py --config configs/pipeline_example.yaml --dry-run"
echo ""
echo "文档:"
echo "  SKILL.md       - 完整说明"
echo "  QUICKSTART.md  - 5分钟上手"
