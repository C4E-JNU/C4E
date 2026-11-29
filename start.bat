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

if not exist "web\out\index.html" (
    echo [2/3] 构建前端静态产物...
    pushd web
    call npm run build:static
    popd
)

echo [3/3] 启动服务：http://localhost:8000
echo   界面与 API 同一个进程，数据在 .\data，工作区在 .\workspace
echo.

start "" http://localhost:8000
call uv run uvicorn api.main:app --host 127.0.0.1 --port 8000
