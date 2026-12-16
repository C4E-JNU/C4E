@echo off
chcp 936 >nul
cd /d "%~dp0"
title C4EAI

:: 清理占用 8080 的旧进程（重复启动时避免端口冲突）
for /f "tokens=5" %%a in ('netstat -ano ^| findstr :8080') do (
    taskkill /F /PID %%a 2>nul
)
timeout /t 2 /nobreak >nul

:: 本地单机版：默认只监听 127.0.0.1（仅本机能连），不连接任何共享库，无需登录。
:: 如需团队共享库 / 多机访问，请自行在此设置 C4EAI_HUB、C4EAI_HOST=0.0.0.0、C4EAI_AUTH=1。

:: 单窗口启动：服务日志就在本窗口；浏览器在服务就绪后自动打开（逻辑见 start.py）
python start.py

echo.
echo 服务已停止。若上方是报错信息，请整段截图反馈。
pause
