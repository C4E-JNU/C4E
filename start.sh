#!/usr/bin/env bash
# macOS / Linux 一键启动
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

echo "[3/3] 启动服务..."
echo "  后端 API: http://localhost:8000"
echo "  前端页面: http://localhost:3000"

uv run uvicorn api.main:app --host 127.0.0.1 --port 8000 &
API_PID=$!
(cd web && npm run dev) &
WEB_PID=$!

trap 'kill $API_PID $WEB_PID 2>/dev/null || true' EXIT INT TERM
wait
