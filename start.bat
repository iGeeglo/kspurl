@echo off
chcp 65001 >nul
echo =========================================
echo   快手视频解析工具 v2.0 (Online)
echo =========================================

REM 检查 Python
python --version >nul 2>&1
if errorlevel 1 (
    echo ❌ 未找到 Python，请先安装 Python 3.10+
    pause
    exit /b 1
)

echo ✅ Python已安装

REM 创建虚拟环境（如果不存在）
if not exist "venv" (
    echo 📦 创建虚拟环境...
    python -m venv venv
)

REM 激活虚拟环境
call venv\Scripts\activate

REM 安装依赖
echo 📦 安装依赖...
pip install -q -r requirements.txt

echo.
echo 🚀 启动服务...
echo    访问地址: http://localhost:5000
echo    按 Ctrl+C 停止
echo.

REM 启动
python app.py

pause
