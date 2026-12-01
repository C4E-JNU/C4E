#!/usr/bin/env bash
# 一键启动。用法：
#   bash start.sh          生产模式：构建前端 → FastAPI 单端口托管 UI+API（:8000）
#   bash start.sh dev      开发模式：后端 :8000 --reload + 前端 :3000 热更新
#   bash start.sh build    只重建前端产物 web/out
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

case "$1" in
  build)
    echo "构建前端静态产物..."
    (cd web && npm run build:static)
    echo "完成：web/out"
    ;;
  dev)
    echo "[3/3] 开发模式：两个进程，各自热更新"
    echo "  后端 http://localhost:8000  （--reload）"
    echo "  前端 http://localhost:3000  （Next 热更新，请求默认打到 :8000）"
    # 后端放后台，前端占前台；Ctrl-C 时一起收掉，避免留孤儿 uvicorn
    .venv/bin/python -m uvicorn api.main:app --host 127.0.0.1 --port 8000 --reload &
    BACK=$!
    trap 'kill $BACK 2>/dev/null || true' EXIT INT TERM
    (cd web && npm run dev)
    ;;
  *)
    if [ ! -f web/out/index.html ]; then
      echo "[3/3] 构建前端静态产物..."
      (cd web && npm run build:static)
    else
      echo "[3/3] 复用已有前端产物 web/out"
      echo "      改过前端代码却没重新构建时界面会是旧的："
      echo "        bash start.sh build   只重建前端"
      echo "        bash start.sh dev     前后端分别热更新"
    fi
    echo
    echo "启动服务：http://localhost:8000"
    echo "  界面与 API 同一个进程，数据在 ./data，工作区在 ./workspace"
    exec uv run uvicorn api.main:app --host 127.0.0.1 --port 8000
    ;;
esac
