@echo off
chcp 65001 >nul
title fastWork v2 - 生产级 Agent 全栈

echo ============================================
echo   fastWork v2  LangGraph + FastAPI + AI SDK
echo ============================================
echo.

cd /d "%~dp0"

if not exist ".venv" (
    echo [1/3] 首次运行，安装 Python 依赖...
    call uv sync
)

if not exist "web\node_modules" (
    echo [2/3] 首次运行，安装前端依赖...
    pushd web
    call npm install
    popd
)

echo [3/3] 启动服务...
echo   后端 API:  http://localhost:8000
echo   前端页面:  http://localhost:3000
echo.

start "fastWork API" cmd /c "uv run uvicorn api.main:app --host 127.0.0.1 --port 8000"
start "fastWork Web" cmd /c "cd /d %~dp0web && npm run dev"

timeout /t 6 >nul
start http://localhost:3000

echo 服务已启动。关闭对应的命令行窗口即可停止。
pause
