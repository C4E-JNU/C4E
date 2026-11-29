# 后端镜像：uv 锁文件安装 + uvicorn
# 主流做法：依赖单独一层，源码变动不重装依赖
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

COPY app ./app
COPY api ./api

EXPOSE 8000

# 容器内必须监听 0.0.0.0，否则宿主机端口映射不通
CMD ["/app/.venv/bin/uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
