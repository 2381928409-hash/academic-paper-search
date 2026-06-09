@echo off
chcp 65001 >nul
title 📚 主题文章搜索工具

echo.
echo ╔══════════════════════════════════════════════════════╗
echo ║          📚  主题文章搜索工具 v1.0                  ║
echo ║  论文检索: Semantic Scholar ^| arXiv ^| CrossRef    ║
echo ╚══════════════════════════════════════════════════════╝
echo.

cd /d "%~dp0"

:: 检查 Python 是否安装
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [✗] 未检测到 Python，请先安装 Python 3.9+
    echo     下载地址: https://www.python.org/downloads/
    pause
    exit /b 1
)

echo [✓] Python 已就绪

:: 安装依赖
echo [→] 检查并安装依赖...
pip install flask requests -q 2>nul
if %errorlevel% neq 0 (
    echo [✗] 依赖安装失败，请检查网络连接
    pause
    exit /b 1
)
echo [✓] 依赖已就绪

:: 获取本机 IP（可选，用于局域网访问）
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do (
    set LOCAL_IP=%%a
    set LOCAL_IP=!LOCAL_IP: =!
    goto :found_ip
)
:found_ip

echo.
echo ═══════════════════════════════════════════════════════
echo   服务正在启动...
echo   本机访问: http://127.0.0.1:5000
if defined LOCAL_IP echo   局域网访问: http://%LOCAL_IP%:5000
echo   按 Ctrl+C 停止服务
echo ═══════════════════════════════════════════════════════
echo.

:: 启动 Flask 服务（会自动打开浏览器）
python app.py

pause
