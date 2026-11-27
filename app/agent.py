"""Agent 内核：LangGraph 1.x create_agent 工厂。

对照老项目：
- 老项目 loop.py 手写的 ReAct 循环 → 这里由 create_agent 托管（框架内置 tools 条件边）
- 老项目 middleware.py 的钩子 → 这里用 LangGraph 原生 AgentMiddleware
- 老项目 context_guard.py 的预算 → 这里由工具返回截断 + 框架状态管理承担
- 老项目 registry.py 的注册表 → 这里 @tool 装饰器 + TOOLS 列表

关键：内核只有这一个入口，FastAPI 只调用 build_agent / run_agent，不碰图细节。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_deepseek import ChatDeepSeek
from langchain.agents import create_agent
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command, interrupt

from .config import settings
from .tools import TOOLS


def _build_model():
    """模型工厂：真实 DeepSeek 或离线 Mock。无 key 自动降级，保证 demo 能跑。"""
    if settings.use_mock:
        # 离线也演示完整链路：工具调用 → 结果回灌 → 流式答案。
        from .mock_model import ToolCallingMock

        return ToolCallingMock()
    return ChatDeepSeek(
        model=settings.model.split(":", 1)[-1],
        api_key=settings.deepseek_api_key,
        temperature=0,
        streaming=True,
    )


def _build_checkpointer():
    """可切换 checkpointer：memory / sqlite / postgres，改环境变量即可。"""
    kind = settings.checkpointer.lower()
    if kind == "sqlite":
        path = Path(settings.sqlite_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        return SqliteSaver.from_conn_string(str(path))
    if kind == "postgres":
        if not settings.postgres_dsn:
            raise ValueError("FW2_CHECKPOINTER=postgres 时必须设置 FW2_POSTGRES_DSN")
        from langgraph.checkpoint.postgres import PostgresSaver

        return PostgresSaver.from_conn_string(settings.postgres_dsn)
    return InMemorySaver()


def build_agent():
    """构建编译好的 LangGraph agent。单例由调用方持有。"""
    return create_agent(
        model=_build_model(),
        tools=TOOLS,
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
