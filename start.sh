#!/bin/bash
# 快手视频解析工具 - Linux/Mac 启动脚本

set -e

echo "========================================="
echo "  快手视频解析工具 v2.0 (Online)"
echo "========================================="

# 检查 Python
if ! command -v python3 &> /dev/null; then
    echo "❌ 未找到 Python3，请先安装 Python 3.10+"
    exit 1
fi

echo "✅ Python: $(python3 --version)"

# 创建虚拟环境（如果不存在）
if [ ! -d "venv" ]; then
    echo "📦 创建虚拟环境..."
    python3 -m venv venv
fi

# 激活虚拟环境
source venv/bin/activate

# 安装依赖
echo "📦 安装依赖..."
pip install -q -r requirements.txt

# 获取端口
PORT=${PORT:-5000}

echo ""
echo "🚀 启动服务..."
echo "   访问地址: http://localhost:${PORT}"
echo "   按 Ctrl+C 停止"
echo ""

# 启动
python app.py
