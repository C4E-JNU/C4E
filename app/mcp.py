"""MCP 客户端：把外部 MCP server 的工具接进本项目的工具表。

主流对照
--------
- Claude Code / Codex / Cursor / WorkBuddy 都是一个形状：settings 里登记 server
  （stdio 的 command+args+env，或远程的 url），启动时各自起进程/连 URL，
  拿到 `tools/list` 之后把每个工具**平铺成模型可见的工具**，名字带命名空间
  （Claude Code 是 `mcp__<server>__<tool>`），调用时转成 `tools/call`。
- 失败隔离是硬要求：一个 server 起不来只能让它自己红着，不能让整轮对话挂掉。
- MCP 工具是"外部副作用"，默认按高风险处理（要审批），可以在配置里显式降级。

为什么要一个后台事件循环
------------------------
MCP 的 Python SDK 全是 async 上下文管理器（stdio_client 连接活着的期间会话才有效），
而本项目的 agent 是同步 LangGraph（工具函数同步调用）。所以这里用一条常驻
事件循环线程托管所有会话，同步侧通过 `run_coroutine_threadsafe` 借用它。
这不是权宜之计：stdio 会话本来就需要一个长活的事件循环，主线程是 uvicorn 的不该占用。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import settings_store

DEFAULT_TIMEOUT = 60.0
# 起进程 + 握手 + 列工具，超过这个时间就当它起不来，别让界面一直转圈
READY_TIMEOUT = 20.0
NAME_RE = re.compile(r"[^A-Za-z0-9_-]")

# 传给子进程的"最小但够用"的环境：只放行定位运行时必需的那些，
# 其余（尤其 *_API_KEY / TOKEN / SECRET）不继承，需要就写在配置的 env 里。
_ENV_ALLOW = (
    "PATH", "Path", "SystemRoot", "SYSTEMROOT", "windir", "TEMP", "TMP", "TMPDIR",
    "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL", "SHELL",
    "PYTHONPATH", "PYTHONHOME", "NODE_PATH", "COMSPEC", "PATHEXT",
)


@dataclass
class ToolInfo:
    name: str
    title: str
    description: str
    schema: dict[str, Any]


@dataclass
class ServerState:
    name: str
    cfg: dict[str, Any]
    status: str = "starting"  # starting | ready | error | stopped | disabled
    error: str = ""
    tools: list[ToolInfo] = field(default_factory=list)
    started_at: float = 0.0
    # 下面三个只在事件循环线程里创建/使用
    session: Any = None
    stop_evt: Any = None
    task: Any = None

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "transport": "http" if self.cfg.get("url") else "stdio",
            "target": self.cfg.get("url") or " ".join(
                [str(self.cfg.get("command") or "")] + [str(a) for a in self.cfg.get("args") or []]
            ).strip(),
            "status": self.status,
            "error": self.error,
            "tools": [{"name": t.name, "title": t.title, "description": t.description} for t in self.tools],
            "toolCount": len(self.tools),
            "risk": self.cfg.get("risk"),
        }


def tool_name(server: str, tool: str) -> str:
    """模型看到的工具名：命名空间化，且只留 ASCII 安全字符。"""
    return f"mcp__{NAME_RE.sub('_', server)}__{NAME_RE.sub('_', tool)}"


def parse_config(raw: str) -> tuple[list[dict[str, Any]], str]:
    """settings 里的 mcp.servers 是一段 JSON 数组。返回 (配置, 错误说明)。"""
    text = (raw or "").strip()
    if not text:
        return [], ""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return [], f"配置不是合法 JSON：{exc.msg}（第 {exc.lineno} 行）"
    if not isinstance(data, list):
        return [], "配置应该是服务器数组，例如 [{...}]"
    out: list[dict[str, Any]] = []
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            return [], f"第 {i + 1} 项不是对象"
        name = str(item.get("name") or "").strip()
        if not name:
            return [], f"第 {i + 1} 项缺少 name"
        if not item.get("command") and not item.get("url"):
            return [], f"服务器「{name}」既没有 command 也没有 url"
        args = item.get("args") or []
        if isinstance(args, str):
            args = args.split()
        out.append(
            {
                "name": name,
                "command": str(item.get("command") or ""),
                "args": [str(a) for a in args],
                "env": {str(k): str(v) for k, v in (item.get("env") or {}).items()},
                "url": str(item.get("url") or ""),
                "cwd": str(item.get("cwd") or "") or None,
                "enabled": item.get("enabled") is not False,
                "risk": item.get("risk"),
            }
        )
    return out, ""


class MCPManager:
    """进程内单例：一条事件循环线程 + 一组常驻会话。"""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._states: dict[str, ServerState] = {}
        self._config_key = ""
        self._gen = 0
        self._lock = threading.RLock()

    # ---------- 事件循环 ----------
    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is None or not self._loop.is_running():
                loop = asyncio.new_event_loop()
                t = threading.Thread(target=loop.run_forever, name="mcp-loop", daemon=True)
                t.start()
                self._loop = loop
                self._thread = t
            return self._loop

    def generation(self) -> int:
        """工具集变化的代数：agent 指纹里带上它，工具连上来之后能自动重建。"""
        return self._gen

    # ---------- 生命周期 ----------
    def ensure(self, configs: list[dict[str, Any]] | None = None) -> None:
        """配置没变就什么都不做；变了就整体重启（配置项通常只有几个）。"""
        if configs is None:
            configs, _ = parse_config(str(settings_store.values().get("mcp.servers") or ""))
        key = json.dumps(configs, sort_keys=True, ensure_ascii=False)
        with self._lock:
            if key == self._config_key:
                return
            self._config_key = key
        self.reload(configs)

    def reload(self, configs: list[dict[str, Any]]) -> None:
        loop = self._ensure_loop()
        with self._lock:
            old = list(self._states.values())
        for st in old:
            self._stop(st)
        with self._lock:
            self._states = {}
            for cfg in configs:
                st = ServerState(name=cfg["name"], cfg=cfg)
                if not cfg.get("enabled", True):
                    st.status = "disabled"
                    self._states[st.name] = st
                    continue
                self._states[st.name] = st
        for st in [s for s in self._states.values() if s.status == "starting"]:
            asyncio.run_coroutine_threadsafe(self._spawn(st), loop)

    async def _spawn(self, st: ServerState) -> None:
        st.stop_evt = asyncio.Event()
        st.task = asyncio.create_task(self._run(st), name=f"mcp:{st.name}")

    async def _run(self, st: ServerState) -> None:
        st.started_at = time.time()
        errlog = None
        try:
            cfg = st.cfg
            if cfg.get("url"):
                from mcp.client.streamable_http import streamable_http_client

                cm = streamable_http_client(cfg["url"])
            else:
                from mcp.client.stdio import StdioServerParameters, stdio_client

                params = StdioServerParameters(
                    command=cfg["command"],
                    args=list(cfg.get("args") or []),
                    env=self._env(cfg),
                    cwd=cfg.get("cwd") or None,
                )
                # 子进程的 stderr 不能直接写进我们的 stderr（会污染服务日志），
                # 也不能丢（起不来时第一现场就在这里面），落到 data/mcp 下。
                errlog = self._open_log(st.name)
                cm = stdio_client(params, **({"errlog": errlog} if errlog else {}))

            async with cm as streams:
                read, write = streams
                from mcp import ClientSession

                async with ClientSession(read, write) as session:
                    await asyncio.wait_for(session.initialize(), timeout=READY_TIMEOUT)
                    listed = await asyncio.wait_for(session.list_tools(), timeout=READY_TIMEOUT)
                    st.session = session
                    st.tools = [
                        ToolInfo(
                            name=t.name,
                            title=(getattr(t, "title", None) or t.name),
                            description=(t.description or "").strip(),
                            # SDK 的字段名是 input_schema，序列化名是 inputSchema
                            schema=getattr(t, "input_schema", None)
                            or getattr(t, "inputSchema", None)
                            or {},
                        )
                        for t in listed.tools
                    ]
                    st.status = "ready"
                    st.error = ""
                    with self._lock:
                        self._gen += 1
                    await st.stop_evt.wait()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # 一个 server 起不来不能影响别的
            st.status = "error"
            st.error = f"{type(exc).__name__}: {exc}"[:400]
            with self._lock:
                self._gen += 1
        finally:
            st.session = None
            if st.status == "ready":
                st.status = "stopped"
            with self._lock:
                self._gen += 1
            if errlog is not None:
                try:
                    errlog.close()
                except Exception:
                    pass

    def _open_log(self, name: str):
        try:
            from .config import settings

            log_dir = Path(settings.data_dir) / "mcp"
            log_dir.mkdir(parents=True, exist_ok=True)
            path = log_dir / f"{NAME_RE.sub('_', name)}.log"
            # 只留最近一次运行：排障看的是"这次为什么起不来"
            return open(path, "w", encoding="utf-8", errors="replace")
        except Exception:
            return None

    def _stop(self, st: ServerState) -> None:
        loop = self._loop
        if loop is None or st.stop_evt is None:
            return
        try:
            loop.call_soon_threadsafe(st.stop_evt.set)
        except RuntimeError:
            return
        deadline = time.time() + 5
        while st.status not in ("stopped", "error", "disabled") and time.time() < deadline:
            time.sleep(0.05)
        if st.task is not None and not st.task.done():
            try:
                loop.call_soon_threadsafe(st.task.cancel)
            except RuntimeError:
                pass

    def _env(self, cfg: dict[str, Any]) -> dict[str, str]:
        base = {k: os.environ[k] for k in _ENV_ALLOW if k in os.environ}
        base.update({str(k): str(v) for k, v in (cfg.get("env") or {}).items()})
        return base

    # ---------- 给同步侧用的接口 ----------
    def states(self) -> list[ServerState]:
        with self._lock:
            return list(self._states.values())

    def all_tools(self) -> list[tuple[str, ToolInfo]]:
        out: list[tuple[str, ToolInfo]] = []
        for st in self.states():
            if st.status != "ready":
                continue
            for t in st.tools:
                out.append((st.name, t))
        return out

    def risk_of(self, full_name: str) -> int:
        """mcp__server__tool 的默认风险：外部副作用，按 2（要审批）算。"""
        parts = full_name.split("__")
        if len(parts) < 3:
            return 2
        server = parts[1]
        for st in self.states():
            if NAME_RE.sub("_", st.name) != server:
                continue
            raw = st.cfg.get("risk")
            try:
                return int(raw) if raw is not None else 2
            except (TypeError, ValueError):
                return 2
        return 2

    def call(self, server: str, tool: str, args: dict[str, Any] | None, timeout: float = DEFAULT_TIMEOUT) -> str:
        st = self._states.get(server)
        if st is None:
            raise RuntimeError(f"没有名为 {server} 的 MCP 服务器")
        if st.status != "ready" or st.session is None:
            raise RuntimeError(f"MCP 服务器 {server} 当前不可用：{st.error or st.status}")
        loop = self._ensure_loop()
        fut = asyncio.run_coroutine_threadsafe(self._invoke(st, tool, args or {}), loop)
        try:
            return fut.result(timeout)
        except TimeoutError:
            fut.cancel()
            raise RuntimeError(f"{server}.{tool} 超过 {timeout:.0f}s 没有返回") from None

    async def _invoke(self, st: ServerState, tool: str, args: dict[str, Any]) -> str:
        res = await st.session.call_tool(tool, args)
        return _render(res)

    def status(self) -> dict[str, Any]:
        states = self.states()
        return {
            "servers": [s.describe() for s in states],
            "ready": sum(1 for s in states if s.status == "ready"),
            "tools": sum(len(s.tools) for s in states),
            "generation": self._gen,
        }


def _render(res: Any) -> str:
    """CallToolResult → 给模型看的文本。图片等非文本内容只标注占位。"""
    parts: list[str] = []
    for item in getattr(res, "content", None) or []:
        kind = getattr(item, "type", "")
        if kind == "text":
            parts.append(str(getattr(item, "text", "")))
        elif kind == "image":
            parts.append(f"[图片 {getattr(item, 'mimeType', '')}]")
        elif kind == "audio":
            parts.append("[音频]")
        elif kind == "resource":
            res_item = getattr(item, "resource", None)
            text = getattr(res_item, "text", None)
            parts.append(text if isinstance(text, str) else f"[资源 {getattr(res_item, 'uri', '')}]")
        elif kind == "resource_link":
            parts.append(f"[链接 {getattr(item, 'uri', '')}]")
        else:
            parts.append(f"[{kind or '未知内容'}]")
    text = "\n".join(p for p in parts if p).strip()
    if getattr(res, "isError", False):
        return f"工具报错：{text or '（没有返回内容）'}"
    return text or "（工具没有返回内容）"


manager = MCPManager()
