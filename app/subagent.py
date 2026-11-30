"""子智能体：`task` 工具 + 受限工具集 + 只回传最终报告。

主流核对（这不是自创设计）：
- Claude Code 的 Task 工具：general-purpose 子代理拿全部工具（唯独没有 Task
  本身，防递归），跑在隔离子上下文里，只有最终报告回到主对话。
- WorkBuddy / deepagents 同形态：聊天里一张 Agent 卡片，内部步骤嵌在卡片里。
- 协议侧：AI SDK UI Message Stream 的自定义 data part 是官方的"进度通道"，
  同一个 id 反复发全量快照，前端拿到的永远是最新一份——不需要自己造增量协议。

代理清单不再写死在这里：`app/agents_store.py` 从 markdown（frontmatter）里读，
内置两种（general-purpose 全工具 / explore 只读）只是兜底，用户可以在设置页里
新建任意多个，字段对齐 ZCode 的 agent profile。task 工具的系统说明由
`make_task_tool()` 在每次构建内核时按当前清单生成，所以新建的代理模型立刻知道。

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

from . import agents_store

# 泵线程在启动 agent.stream 之前 set；task 工具运行时读取并调用。
# 没有它（自动化调度、测试）子代理照跑，只是面板看不到 live 步骤。
_EMIT: ContextVar[Callable[[str], None] | None] = ContextVar("subagent_emit", default=None)

# 单条文本步骤在面板里保留的字符数：面板是给人扫一眼的，不是日志
_TEXT_STEP_LIMIT = 2000

# 描述文案用：内置两种的短标签（前端卡片头部也用它）
SUBAGENT_TYPES: dict[str, dict[str, Any]] = {
    name: {"desc": spec["description"], "tools": spec["tools"]}
    for name, spec in agents_store.BUILTIN.items()
}

READ_ONLY = agents_store.READ_ONLY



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


# ---- 代理清单与工具集 ----

def _profile(kind: str) -> dict[str, Any]:
    """按当前工作目录解析代理：项目级 > 用户级 > 内置。

    子代理在 pump 线程里跑，cwd 已经由 paths.use_workspace 切到分组目录，
    所以同一个内核在不同任务里能看到各自分组的 `.c4e/agents`。
    """
    from . import paths

    try:
        return agents_store.resolve(kind, str(paths.current_cwd()))
    except agents_store.AgentError:
        return agents_store._builtin("general-purpose")


def _sub_tools(kind: str | dict[str, Any]) -> list:
    """工具边界由 profile 的 tools/disallowedTools 决定，不是写死的两档。

    - tools: "*" → 全部工具，唯独没有 task 自己（Claude Code 同规则，防递归），
      也没有计划模式工具：计划是主对话与用户之间的约定，子代理不该碰。
    - tools: [名字…] → 白名单；空列表 = 一个工具都不给（纯推理代理）。
    """
    from . import mcp_tools
    from .tools import TOOLS

    spec = _profile(kind) if isinstance(kind, str) else kind
    deny = set(spec.get("disallowedTools") or []) | {"task", "enter_plan_mode", "exit_plan_mode"}
    from . import custom_tools

    # 子代理同样只看"没被关掉"的工具：用户在设置里关了什么，子代理也不该绕过
    pool = custom_tools.filter_tools([*TOOLS, *mcp_tools.build_mcp_tools(), *custom_tools.build_custom_tools()])
    allowed = spec.get("tools")
    if allowed == "*" or allowed is None:
        return [t for t in pool if t.name not in deny]
    names = set(allowed)
    return [t for t in pool if t.name in names and t.name not in deny]


def _run_task(
    description: str,
    prompt: str,
    subagent_type: str = "general-purpose",
    tool_call_id: str = "",
) -> str:
    spec = _profile(subagent_type)
    kind = spec["name"]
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
                "color": spec.get("color") or "blue",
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

        agent = build_subagent(cfg, spec)
        # 独立 thread：子代理的对话不进主对话的 checkpointer 线程，
        # 但仍落在同一个 SQLite 里，重启后可查（主流：子代理轨迹可追溯）。
        session = _current_session()
        config = {
            "configurable": {"thread_id": f"{session or 'anon'}:sub:{(tool_call_id or 'task')[:12]}"},
            "recursion_limit": int(spec.get("maxTurns") or 100),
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


def _task_doc(profs: dict[str, dict[str, Any]]) -> str:
    lines = "\n".join(f"    - {name}：{p['description']}" for name, p in profs.items())
    return (
        "派出一个子智能体去独立完成一项任务，只把最终报告带回主对话。\n\n"
        "    适合可以整体交出去的独立工作：大范围检索与汇总、多文件排查、\n"
        "    一段需要反复试错的探索。description 用一句话说明要做什么（显示在面板上），\n"
        "    prompt 是给子智能体的完整指令，要自包含——它看不到当前的对话历史。\n"
        "    subagent_type 从当前可用的代理里选（默认 general-purpose）：\n"
        f"{lines}\n"
    )


def make_task_tool():
    """按当前代理清单生成 task 工具。

    为什么不是模块级单例：工具说明里要列出"当前有哪些代理"，用户新建一个
    子智能体后模型必须立刻知道；内核按配置指纹重建时这里会重新生成。
    """
    profs = agents_store.all_profiles()

    def _task(
        description: str,
        prompt: str,
        subagent_type: str = "general-purpose",
        tool_call_id: Annotated[str, InjectedToolCallId] = "",
    ) -> str:
        return _run_task(description, prompt, subagent_type, tool_call_id)

    _task.__name__ = "task"
    _task.__doc__ = _task_doc(profs)
    return tool(_task)


# 兼容旧引用（工具注册表、测试）：行为与内核里那一份完全相同，只是说明是导入时的快照
task = make_task_tool()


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
