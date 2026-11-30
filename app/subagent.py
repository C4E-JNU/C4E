"""子智能体：`task` 工具 + 受限工具集 + 只回传最终报告。

主流核对（这不是自创设计）：
- Claude Code 的 Task 工具：general-purpose 子代理拿全部工具（唯独没有 Task
  本身，防递归），跑在隔离子上下文里，只有最终报告回到主对话。
- WorkBuddy / deepagents 同形态：聊天里一张 Agent 卡片，内部步骤嵌在卡片里。
- 协议侧：AI SDK UI Message Stream 的自定义 data part 是官方的"进度通道"，
  同一个 id 反复发全量快照，前端拿到的永远是最新一份——不需要自己造增量协议。

两种子代理（对齐 Claude Code 的最小集合）：
- general-purpose：全部工具（除 task）。适合"需要自己动手改文件/跑命令"的任务。
- explore：只读工具子集。适合"查资料、读代码、汇总信息"，不会动用户的文件。

事件外发的坑（实测）：
- 工具在 pump 线程里执行， pump 线程的 ContextVar 在工具里可见（tools.py 的
  cwd / permissions 就是这么传的）。所以 emitter 也走 ContextVar：泵线程启动前
  set 一个"把帧推进 SSE 队列"的函数，task 工具运行时直接调用。
- 子代理的帧**绕过** translate()：它们不是主对话的协议帧，是 data part，
  混进 translate 的状态机会把它的 text/tool 累积器全部污染。
"""
from __future__ import annotations

import json
import time
from contextvars import ContextVar
from typing import Any, Callable

from langchain_core.messages import HumanMessage
from langchain_core.tools import InjectedToolCallId, tool
from typing_extensions import Annotated

# 泵线程在启动 agent.stream 之前 set；task 工具运行时读取并调用。
# 没有它（自动化调度、测试）子代理照跑，只是面板看不到 live 步骤。
_EMIT: ContextVar[Callable[[str], None] | None] = ContextVar("subagent_emit", default=None)

# 子代理步数上限：LangGraph 每"思考+调工具"算 2 步，默认 25 太容易撞顶
_RECURSION_LIMIT = 100

# 单条文本步骤在面板里保留的字符数：面板是给人扫一眼的，不是日志
_TEXT_STEP_LIMIT = 2000


def set_emitter(fn: Callable[[str], None] | None):
    """泵线程调用：注册一个 SSE 帧出口。返回 token 用于 finally 复位。"""
    return _EMIT.set(fn)


def reset_emitter(token) -> None:
    """与 set_emitter 配对：一轮结束后撤掉出口，避免把下一轮的帧发错地方。"""
    _EMIT.reset(token)


def _emit(frame: dict[str, Any]) -> None:
    fn = _EMIT.get()
    if fn is None:
        return
    try:
        fn(f"data: {json.dumps(frame, ensure_ascii=False)}\n\n")
    except Exception:  # noqa: BLE001 - 面板失联不能弄死工具本身
        pass


# ---- 两种子代理的工具集 ----

READ_ONLY = ["calculator", "files_read", "files_list", "search_grep", "web_search", "web_fetch"]

SUBAGENT_TYPES: dict[str, dict[str, str]] = {
    "general-purpose": {
        "desc": "全能子代理：可以读写文件、执行命令、搜索网页",
        "tools": "*",
    },
    "explore": {
        "desc": "只读子代理：只能读文件、搜索，不能修改任何东西",
        "tools": "ro",
    },
}


def _sub_tools(kind: str) -> list:
    from . import mcp_tools
    from .tools import TOOLS

    spec = SUBAGENT_TYPES.get(kind) or SUBAGENT_TYPES["general-purpose"]
    if spec["tools"] == "ro":
        return [t for t in TOOLS if t.name in READ_ONLY]
    # general-purpose 拿全部工具，唯独没有 task 自己（Claude Code 同规则，防递归）
    # 也没有计划模式工具：计划是主对话与用户之间的约定，子代理不该碰
    return [
        t for t in [*TOOLS, *mcp_tools.build_mcp_tools()]
        if t.name not in ("enter_plan_mode", "exit_plan_mode")
    ]


@tool
def task(
    description: str,
    prompt: str,
    subagent_type: str = "general-purpose",
    tool_call_id: Annotated[str, InjectedToolCallId] = "",
) -> str:
    """派出一个子智能体去独立完成一项任务，只把最终报告带回主对话。

    适合可以整体交出去的独立工作：大范围检索与汇总、多文件排查、
    一段需要反复试错的探索。description 用一句话说明要做什么（显示在面板上），
    prompt 是给子智能体的完整指令，要自包含——它看不到当前的对话历史。
    subagent_type：general-purpose（可改文件跑命令）或 explore（只读）。
    """
    kind = subagent_type if subagent_type in SUBAGENT_TYPES else "general-purpose"
    cfg = _values()
    steps: list[dict[str, Any]] = []
    report = ""
    error = ""
    t0 = time.time()

    def snapshot(status: str) -> None:
        _emit({
            "type": "data-subagent",
            "id": tool_call_id or "task",
            "data": {
                "status": status,
                "type": kind,
                "desc": description,
                "steps": steps,
                "report": report,
                "error": error,
                "elapsedMs": int((time.time() - t0) * 1000),
            },
        })

    snapshot("running")
    try:
        from .agent import build_subagent

        agent = build_subagent(cfg, kind)
        # 独立 thread：子代理的对话不进主对话的 checkpointer 线程，
        # 但仍落在同一个 SQLite 里，重启后可查（主流：子代理轨迹可追溯）。
        session = _current_session()
        config = {
            "configurable": {"thread_id": f"{session or 'anon'}:sub:{(tool_call_id or 'task')[:12]}"},
            "recursion_limit": _RECURSION_LIMIT,
        }

        pending_text: dict[str, Any] | None = None
        # 工具调用按 id 累积（与 stream_protocol 同一套坑：流式期间 chunk.tool_calls
        # 的 args 永远不完整，只有 tool_call_chunks 逐片给；id 在第一片出现）
        live_calls: dict[str, dict[str, Any]] = {}

        def flush_text() -> None:
            nonlocal pending_text
            if pending_text and (pending_text.get("text") or "").strip():
                steps.append(pending_text)
                snapshot("running")
            pending_text = None

        for chunk, _meta in agent.stream(
            {"messages": [HumanMessage(content=prompt)]},
            config=config,
            stream_mode="messages",
        ):
            cls = type(chunk).__name__
            if cls == "AIMessageChunk":
                # 思维链不算步骤：面板跟主对话一样只展示可核对的动作
                text = chunk.content if isinstance(chunk.content, str) else ""
                if text:
                    if pending_text is None:
                        pending_text = {"kind": "text", "text": "", "at": _now()}
                    pending_text["text"] += text
                    if len(pending_text["text"]) > _TEXT_STEP_LIMIT:
                        pending_text["text"] = pending_text["text"][:_TEXT_STEP_LIMIT] + "…"
                        flush_text()
                for tcc in getattr(chunk, "tool_call_chunks", None) or []:
                    if not isinstance(tcc, dict):
                        tcc = dict(tcc)
                    cid = tcc.get("id")
                    if cid and cid not in live_calls:
                        # 新调用：登记一张步骤卡；参数边流边更新 brief
                        flush_text()
                        live_calls[cid] = {
                            "kind": "tool", "name": tcc.get("name") or "tool",
                            "brief": "", "raw": "", "at": _now(),
                        }
                        steps.append(live_calls[cid])
                        snapshot("running")
                    slot = live_calls.get(cid or "")
                    if slot is None:
                        continue
                    if tcc.get("name") and not slot["name"]:
                        slot["name"] = tcc["name"]
                    slot["raw"] += tcc.get("args") or ""
                    slot["brief"] = _brief_args(_parse_args(slot["raw"]))
            elif cls == "ToolMessage":
                out = chunk.content if isinstance(chunk.content, str) else str(chunk.content)
                for st in reversed(steps):
                    if st.get("kind") == "tool" and "result" not in st:
                        st["result"] = out[:160]
                        st["ok"] = not out.startswith(("失败", "拒绝", "执行失败", "读取失败", "搜索失败"))
                        break
                snapshot("running")

        # 最终报告：从子代理状态里取最后一条 AI 消息，比拼 chunk 可靠
        state = agent.get_state(config)
        msgs = (state.values or {}).get("messages") or []
        for m in reversed(msgs):
            if type(m).__name__ == "AIMessage":
                c = m.content
                report = c if isinstance(c, str) else "".join(
                    p.get("text", "") for p in c if isinstance(p, dict)
                )
                break
        if not report.strip():
            report = "子智能体没有产出文本报告。"
    except Exception as exc:  # noqa: BLE001 - 子代理失败要作为结果回给模型，不是炸掉这一轮
        error = f"{type(exc).__name__}: {exc}"
        report = f"子智能体执行失败：{error}"

    flush_text()
    snapshot("done")
    return report


def _brief_args(args: dict[str, Any]) -> str:
    parts = []
    for k, v in list(args.items())[:3]:
        s = str(v).replace("\n", " ")[:60]
        parts.append(f"{k}={s}")
    return " ".join(parts)


def _parse_args(raw: str) -> dict[str, Any]:
    try:
        v = json.loads(raw) if raw else {}
        return v if isinstance(v, dict) else {"input": v}
    except (ValueError, TypeError):
        return {}


def _now() -> int:
    return int(time.time() * 1000)


def _current_session() -> str:
    from . import permissions
    return permissions.current_session()


def _values() -> dict[str, Any]:
    from . import settings_store
    return settings_store.values()


def describe_task_tool() -> dict[str, str] | None:
    """给 /api/tools 的声明。设置里关掉子智能体时前端就不该看到这张卡。"""
    if not _values().get("agent.subagents", True):
        return None
    return {
        "name": "task",
        "label": "子智能体",
        "intent": "agent",
        "hint": "任务描述与指令",
        "risk": "1",
        "description": (task.description or "").strip().split("\n")[0][:120],
    }


def is_enabled() -> bool:
    return bool(_values().get("agent.subagents", True))
