#!/usr/bin/env bash
# 一键启动（单端口）：构建静态前端 → FastAPI 同时托管 UI 与 API。
# 开发模式（热更新）见 README：后端 8000 + `npm run dev` 3000。
set -e
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  echo "[1/3] 安装 Python 依赖..."
  uv sync
fi
if [ ! -d web/node_modules ]; then
  echo "[2/3] 安装前端依赖..."
  (cd web && npm install)
fi
if [ ! -f web/out/index.html ]; then
  echo "[2/3] 构建前端静态产物..."
  (cd web && npm run build:static)
fi

echo "[3/3] 启动服务：http://localhost:8000"
echo "  界面与 API 同一个进程，数据在 ./data，工作区在 ./workspace"

exec uv run uvicorn api.main:app --host 127.0.0.1 --port 8000
