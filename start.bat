@echo off
chcp 936 >nul
setlocal
title fastWork v2
cd /d "%~dp0"

echo ============================================
echo   fastWork v2  LangGraph + FastAPI + AI SDK
echo ============================================
echo.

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

if /i "%~1"=="dev" (
    echo [3/3] 开发模式：两个窗口，各自热更新
    echo   后端 http://localhost:8000  （--reload，改 Python 自动重启）
    echo   前端 http://localhost:3000  （Next 热更新，改前端立即生效）
    echo   前端默认把请求打到 8000，后端 CORS 已放行 3000
    echo.
    start "fastWork 后端 8000" cmd /k ".venv\Scripts\python.exe -m uvicorn api.main:app --host 127.0.0.1 --port 8000 --reload"
    start "fastWork 前端 3000" cmd /k "cd web && npm run dev"
    echo 两个窗口已弹出。等前端打印 ready 后，打开 http://localhost:3000
    echo 关掉那两个窗口即停止服务（本窗口可以关）。
    exit /b 0
)

if /i "%~1"=="build" (
    echo 构建前端静态产物...
    pushd web
    call npm run build:static
    popd
    echo.
    echo 构建结束。产物在 web\out，若上方有报错则说明失败。
    exit /b 0
)

echo [3/3] 检查前端产物...
if not exist "web\out\index.html" (
    echo       没有产物，开始构建（约 20 秒）...
    pushd web
    call npm run build:static
    popd
) else (
    echo       复用已有产物 web\out
    echo       注意：改过前端源码必须重新构建，否则界面还是旧的。
    echo             start.bat build   只重建前端
    echo             start.bat dev     前后端分别热更新
)
echo.
echo 正在启动：http://localhost:8000
echo   界面与 API 同一个进程；数据在 .\data，工作区在 .\workspace
echo   首次启动要加载模块，约 10 秒后才开始监听，别急着刷新
echo   关闭本窗口即停止服务
echo.
call uv run uvicorn api.main:app --host 127.0.0.1 --port 8000
exit /b 0
