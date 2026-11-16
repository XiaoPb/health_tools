# SPO2 Pipeline Skill 安装脚本（Windows）

$ErrorActionPreference = "Stop"

Write-Host "=== SPO2 Pipeline Skill 安装 ===" -ForegroundColor Cyan

# 检查 Python 版本
$pythonVersion = python --version 2>&1 | Select-String -Pattern "\d+\.\d+\.\d+"
Write-Host "检测到 Python 版本: $($pythonVersion.Matches.Value)"

$versionParts = $pythonVersion.Matches.Value -split '\.'
if ([int]$versionParts[0] -lt 3 -or ([int]$versionParts[0] -eq 3 -and [int]$versionParts[1] -lt 10)) {
    Write-Host "错误: 需要 Python 3.10 或更高版本" -ForegroundColor Red
    exit 1
}

# 检查 ghealth_tools
Write-Host "检查 ghealth_tools..."
try {
    $ghealthVersion = python -c "import health_tools; print(health_tools.__version__)" 2>$null
    Write-Host "ghealth-tools 版本: $ghealthVersion"
} catch {
    Write-Host "错误: 未安装 ghealth-tools" -ForegroundColor Red
    Write-Host "请先运行: pip install ghealth-tools>=1.5.0"
    exit 1
}

# 检查可选依赖
Write-Host "检查可选依赖..."
try {
    python -c "import matplotlib" 2>$null
} catch {
    Write-Host "警告: matplotlib 未安装，绘图功能将不可用" -ForegroundColor Yellow
    Write-Host "可选安装: pip install matplotlib"
}

Write-Host ""
Write-Host "✓ SPO2 Pipeline Skill 安装完成！" -ForegroundColor Green
Write-Host ""
Write-Host "快速开始:"
Write-Host "  python scripts/spo2_pipeline.py --help"
Write-Host "  python scripts/spo2_pipeline.py --config configs/pipeline_example.yaml --dry-run"
Write-Host ""
Write-Host "文档:"
Write-Host "  SKILL.md       - 完整说明"
Write-Host "  QUICKSTART.md  - 5分钟上手"
