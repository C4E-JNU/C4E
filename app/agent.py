"""Agent 内核：LangGraph 1.x create_agent 工厂。

对照老项目：
- 老项目 loop.py 手写的 ReAct 循环 → 这里由 create_agent 托管（框架内置 tools 条件边）
- 老项目 middleware.py 的钩子 → 这里用 LangGraph 原生 AgentMiddleware
- 老项目 context_guard.py 的预算 → 这里由工具返回截断 + 框架状态管理承担
- 老项目 registry.py 的注册表 → 这里 @tool 装饰器 + TOOLS 列表

关键：内核只有这一个入口，FastAPI 只调用 build_agent / run_agent，不碰图细节。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_deepseek import ChatDeepSeek
from langchain.agents import create_agent
from langchain.agents.middleware import SummarizationMiddleware
from langgraph.checkpoint.sqlite import SqliteSaver

from .config import settings
from .tools import TOOLS


def _build_model():
    """模型工厂：真实 DeepSeek 官方 provider，不做离线降级。"""
    return ChatDeepSeek(
        model=settings.model.split(":", 1)[-1],
        api_key=settings.deepseek_api_key,
        temperature=0,
        streaming=True,
    )


def _build_middleware():
    """上下文压缩：用框架自带的摘要中间件，不手写。

    对照 DSH 的 compaction（阈值 0.8、保留 16%）：这里是 LangChain 官方实现，
    语义一致——超过预算的 80% 就把较早的消息压成一段摘要，只保留最近 20 条。
    为什么保留"消息条数"而不是"token 比例"：工具结果长短差异极大，按条数保留
    更可预测；按比例保留容易一次留太少、丢掉刚刚建立的上下文。
    """
    return [
        SummarizationMiddleware(
            model=_build_model(),
            trigger=("tokens", int(settings.context_budget * 0.8)),
            keep=("messages", 20),
        )
    ]


def _build_checkpointer():
    """单一 SQLite checkpointer：WAL 模式，零外部服务，重启不丢会话。

    50 人规模单库足够，不搞多后端切换——那是框架能力，不是产品功能。
    """
    path = Path(settings.sqlite_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 不用 from_conn_string——它返回上下文管理器（反直觉），直接构造拿实例。
    conn = sqlite3.connect(str(path), check_same_thread=False)
    # WAL：读写不互相阻塞，崩溃安全，50 人并发绰绰有余
    conn.execute("PRAGMA journal_mode=WAL")
    saver = SqliteSaver(conn)
    saver.setup()  # 首次建表，幂等；不调的话首次 stream 才隐式建，容易踩空
    return saver


def build_agent():
    """构建编译好的 LangGraph agent。单例由调用方持有。"""
    return create_agent(
        model=_build_model(),
        tools=TOOLS,
        middleware=_build_middleware(),
        checkpointer=_build_checkpointer(),
        system_prompt=settings.system_prompt,
    )


def to_langchain_messages(ui_messages: list[dict]) -> list:
    """AI SDK UIMessage[] → LangChain messages。

    AI SDK 发来的每条消息形如 {role, parts:[{type:'text', text:'...'}]}。
    这里只取文本部分；工具轨迹由服务端生成，不信任前端传回的工具消息。
    """
    out = []
    for m in ui_messages:
        role = m.get("role")
        text = "".join(
            p.get("text", "")
            for p in m.get("parts", [])
            if isinstance(p, dict) and p.get("type") == "text"
        )
        if not text:
            continue
        if role == "user":
            out.append(HumanMessage(content=text))
        elif role == "assistant":
            out.append(AIMessage(content=text))
        elif role == "system":
            out.append(SystemMessage(content=text))
    return out


def stream_events(agent, ui_messages: list[dict], session_id: str):
    """同步事件流生成器：把 LangGraph 的 stream 事件吐给上层翻译协议。

    thread_id = session_id 是生产级多轮的关键——同一会话续接，不同会话隔离。
    """
    config = {"configurable": {"thread_id": session_id}}
    inputs = {"messages": to_langchain_messages(ui_messages)}
    # stream_mode="messages" 产出 (chunk, meta) 二元组：
    #   chunk 是 AIMessageChunk / ToolMessage，meta 带 langgraph_node。
    # 协议翻译器靠这三类信号区分「工具调用 / 工具结果 / 文本增量」。
    yield from agent.stream(inputs, config=config, stream_mode="messages")
