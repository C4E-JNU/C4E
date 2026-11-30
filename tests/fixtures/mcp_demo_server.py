"""一个最小的 stdio MCP 服务器：给测试和本地演示用，不依赖网络。

用途：
1. 验证 app/mcp.py 的连接、握手、tools/list、tools/call 全链路；
2. 演示 MCP 工具的 schema 是怎么变成模型可见参数的（有必填/可选/枚举/数组）。

跑法（一般由 fastWork 自己按配置拉起）：
    python tests/fixtures/mcp_demo_server.py
"""
from __future__ import annotations

import os
import platform
import sys
from datetime import datetime
from typing import Literal

from mcp.server.mcpserver import MCPServer

server = MCPServer("demo", instructions="fastWork-v2 本地演示服务器")


@server.tool()
def add(a: float, b: float) -> str:
    """把两个数相加。"""
    return f"{a + b:g}"


@server.tool()
def echo(text: str, times: int = 1, style: Literal["plain", "upper", "reverse"] = "plain") -> str:
    """把文本重复 times 次，可选大小写/反转样式。"""
    t = text
    if style == "upper":
        t = t.upper()
    elif style == "reverse":
        t = t[::-1]
    return " | ".join([t] * max(1, times))


@server.tool()
def host_info(fields: list[str] | None = None) -> str:
    """返回运行这个 MCP 服务器的主机信息（演示数组参数与可选参数）。"""
    info = {
        "os": f"{platform.system()} {platform.release()}",
        "python": sys.version.split()[0],
        "cwd": os.getcwd(),
        "now": datetime.now().isoformat(timespec="seconds"),
    }
    keys = fields or list(info)
    return ", ".join(f"{k}={info[k]}" for k in keys if k in info)


@server.tool()
def fail_on_purpose() -> str:
    """故意抛异常：用来验证"工具报错"能作为结果回给模型而不是炸掉这一轮。"""
    raise ValueError("这是故意失败的工具")


if __name__ == "__main__":
    server.run("stdio")
