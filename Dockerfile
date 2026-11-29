# 单镜像：前端静态构建 → Python 运行时托管 UI + API。
#
# 为什么合并成一个服务：
# UI 是纯客户端（全部 use client），构建产物 out/ 可以直接交给 FastAPI。
# 两个容器（next start + uvicorn）多一层网络跳转、多一次 CORS 配置、
# 多一份 Node 运行时——对 50 人规模的产品没有任何收益。
# 主流对照：Open WebUI、LibreChat、Dify 的"单镜像 + 单端口"都是这个形态。

# ---------- 1. 前端静态构建 ----------
FROM node:22-slim AS web
WORKDIR /web
ENV NEXT_TELEMETRY_DISABLED=1

# 依赖单独一层：源码改动不重装 node_modules
COPY web/package.json web/package-lock.json ./
RUN npm ci

COPY web/ ./
# 产物 out/，API 走同源相对路径 /api/chat
RUN npm run build:static

# ---------- 2. 运行时 ----------
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    FW2_HOST=0.0.0.0 \
    FW2_PORT=8000 \
    FW2_STATIC_DIR=/app/web/out \
    FW2_DATA_DIR=/data \
    FW2_SQLITE_PATH=/data/checkpoints.sqlite \
    FW2_WORKSPACE=/workspace \
    FW2_CORS_ORIGINS=http://localhost:8000,http://127.0.0.1:8000

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

COPY app ./app
COPY api ./api
COPY --from=web /web/out ./web/out

# 非 root 运行：容器逃逸的收益因此大幅下降
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data /workspace \
    && chown -R app:app /data /workspace /app
USER app

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"

CMD ["/app/.venv/bin/uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
