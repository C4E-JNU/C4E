"""PyInstaller 入口：桌面端打包后由它启动 uvicorn。

为什么不直接 `python -m uvicorn`：打包后没有 Python 解释器与 site-packages，
必须有一个可执行入口把参数固定下来。端口与数据目录由 Electron 通过环境变量传入。
"""
from __future__ import annotations

import os

import uvicorn

from api.main import app


def main() -> None:
    host = os.environ.get("FW2_HOST", "127.0.0.1")
    port = int(os.environ.get("FW2_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
