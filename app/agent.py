"""Agent 内核：LangGraph 1.x create_agent 工厂。

对照老项目：
- 老项目 loop.py 手写的 ReAct 循环 → 这里由 create_agent 托管（框架内置 tools 条件边）
- 老项目 middleware.py 的钩子 → 这里用 LangGraph 原生 AgentMiddleware
- 老项目 context_guard.py 的预算 → 这里由工具返回截断 + 框架状态管理承担
- 老项目 registry.py 的注册表 → 这里 @tool 装饰器 + TOOLS 列表

关键：内核只有这一个入口，FastAPI 只调用 get_agent / stream_events，不碰图细节。

参数化（为什么是"重建"而不是"运行时改"）
----------------------------------------
模型、温度、中间件阈值在 create_agent 编译期就固定了，框架没有提供热改接口。
所以设置页改完参数后，这里按**参数指纹**重建 agent；checkpointer 是进程级单例，
重建不会丢会话状态（状态在 SQLite 里，不在 agent 对象里）。
这与主流做法一致：Claude Code 改配置要重启会话，Cursor 改模型参数下一轮生效。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from pathlib import Path

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    SummarizationMiddleware,
    dynamic_prompt,
    hook_config,
)
from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, SystemMessage, ToolMessage
from langchain_core.messages.utils import count_tokens_approximately
from langchain_deepseek import ChatDeepSeek
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph.message import REMOVE_ALL_MESSAGES

from . import agents_store, checkpoints, custom_tools, docgraph, env_context, events, graph, hooks, instructions, library, mcp, media, memory, paths, permissions, plan, providers, provider_errors, settings_store, skills, xwiki
from .config import settings
from .mcp_tools import build_mcp_tools
from .tools import TOOLS

# checkpointer 必须进程级唯一：每轮重建 agent 时如果新建连接，
# 50 个会话就会泄漏 50 条 SQLite 连接，WAL 文件也会被反复打开。
_CHECKPOINTER: SqliteSaver | None = None
_CP_LOCK = threading.Lock()

# 已编译 agent 的缓存：指纹不变就复用
_CACHE: dict[str, object] = {"fingerprint": None, "agent": None}
_CACHE_LOCK = threading.Lock()


def _build_model(cfg: dict):
    """模型工厂：按供应商配置建客户端，不做离线降级。

    两家客户端而不是一家：
    - `client == "deepseek"` → ChatDeepSeek。DeepSeek 的 reasoning 字段由它处理，
      官方通道继续用它，避免"为了统一而统一"引入回归。
    - 其余 → ChatOpenAI + 自定义 base_url。月之暗面/智谱/百炼/xAI/硅基流动/
      OpenRouter/Ollama 都是 OpenAI 兼容端点，一个客户端够用。

    api_key 为空时照样构造（让供应商返回 401），不在这里做假成功：
    没有密钥就该让用户看到"未配置密钥"，而不是模型悄悄降级成别的东西。
    """
    spec = providers.spec(cfg["model.name"])
    common = dict(
        model=spec["model"],
        api_key=spec["api_key"],
        temperature=cfg["model.temperature"],
        max_tokens=int(cfg["model.maxTokens"]) or None,
        top_p=cfg["model.topP"],
        streaming=True,
    )
    if spec["client"] == "deepseek":
        # 官方默认地址已在库里，显式传更稳（用户可能改成中转地址）
        kwargs = dict(common)
        if spec["base_url"]:
            kwargs["base_url"] = spec["base_url"]
        return ChatDeepSeek(**kwargs)
    return ChatOpenAI(base_url=spec["base_url"] or None, **common)


PRUNE_MARK = "…（此工具结果已裁剪，原文不在上下文里）…"


def _prune_text(text: str, head: int = 900, tail: int = 300) -> str:
    """超长工具结果 → 头 + 裁剪标记 + 尾。已裁过的原样返回，避免反复裁成渣。"""
    if not text or PRUNE_MARK in text or len(text) <= head + tail + 200:
        return text
    return text[:head] + f"\n{PRUNE_MARK}\n" + text[-tail:]


class PruneToolResults(AgentMiddleware):
    """压缩的前置阶段：把历史里超预算的旧工具结果裁掉，腾出空间。

    为什么自己写而不用框架的 ContextEditingMiddleware（2026-12-01）
    --------------------------------------------------------------
    框架那个是 `wrap_model_call`，只对**本次请求**的 messages 做 deepcopy
    裁剪，**不写回状态**；而 SummarizationMiddleware 是 `before_model`，
    数的是 `state["messages"]`。两者简单串起来的效果是：裁剪完全不影响摘要
    判断，状态还越滚越大，每一步都白裁一遍。
    dsh 的做法是 `compaction-tool-result-pruner` 与 `compaction-basic` 并列
    挂载、pruner 先跑，裁完压力可能就已经解除、不必再花一次模型调用。这里
    按同样语义实现成 before_model，并把新状态返回，裁剪才真正生效。

    保留最近 keep 条工具结果不动：正在推进的那几步往往要用到刚拿到的输出。
    """

    def __init__(self, *, trigger: int, keep: int = 3,
                 head: int = 900, tail: int = 300) -> None:
        super().__init__()
        self.trigger = int(trigger)
        self.keep = max(0, int(keep))
        self.head = int(head)
        self.tail = int(tail)

    def before_model(self, state, runtime):  # noqa: ARG002 - 框架签名
        msgs = state.get("messages") or []
        if not msgs or count_tokens_approximately(msgs) <= self.trigger:
            return None
        tool_idx = [i for i, m in enumerate(msgs) if isinstance(m, ToolMessage)]
        keep_idx = set(tool_idx[-self.keep:]) if self.keep else set()
        out: list = []
        changed = False
        for i, m in enumerate(msgs):
            if i in keep_idx or not isinstance(m, ToolMessage):
                out.append(m)
                continue
            body = m.content if isinstance(m.content, str) else str(m.content)
            pruned = _prune_text(body, self.head, self.tail)
            if pruned == body:
                out.append(m)
                continue
            changed = True
            out.append(m.model_copy(update={"content": pruned}))
        if not changed:
            return None
        # 整表替换：LangGraph 的 state 不支持原地改某条消息，只能 remove_all 后重放
        return {"messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES), *out]}


CONTINUE_MARK = "[[fw2:continue]]"

class ContinueOnTruncation(AgentMiddleware):
    """输出被输出上限截断时，让模型自己接着说下去（自动化续写）。

    为什么需要它：`finish_reason == "length"` 不是错误，请求是成功返回的，只是
    回答写到一半被 `max_tokens` 掐了。我们原来把它当正常结束——用户看到的就是
    "话说一半没了"，还会以为模型就这水平。主流（ZCode 的
    `output-token-continuation`）的做法是追一条"继续"，最多 N 次。

    实现细节：`after_model` 返回 `{"jump_to": "model"}` 把控制流打回模型节点，
    这条边只在 `@hook_config(can_jump_to=["model"])` 声明过时才存在（已核
    `langchain.agents.factory` 的 `_add_middleware_edge` / `_resolve_jump`）。
    续写的指令作为一条带标记的用户消息进状态，界面上不会多出气泡——前端消息
    由事件日志派生，这条合成消息不写日志。

    带 tool_calls 的截断一律不续写：参数 JSON 断了再"接着说"，模型会开始复述
    半个 JSON，把状态搞得更乱；那种情况应该报错让用户提高上限。
    """

    def __init__(self, *, max_continues: int = 2) -> None:
        super().__init__()
        self.max_continues = max(0, int(max_continues))

    def _instruction(self) -> str:
        return (
            f"{CONTINUE_MARK} 上一条回答被输出长度上限截断了。"
            "请**从被截断处直接接着写**，不要重复已经写过的内容，不要重新开头，"
            "也不要解释这件事。如果内容确实已经写完，只回复「（已结束）」。"
        )

    @hook_config(can_jump_to=["model"])
    def after_model(self, state, runtime):  # noqa: ARG002 - 框架签名
        if self.max_continues <= 0:
            return None
        msgs = state.get("messages") or []
        if not msgs:
            return None
        if not provider_errors.is_truncated(msgs[-1]):
            return None
        # 已经续过几次：数状态里的续写标记，不另存计数器，避免与 checkpointer 不同步
        used = sum(
            1 for m in msgs
            if isinstance(m, HumanMessage) and CONTINUE_MARK in str(m.content)
        )
        # 续写次数已用尽：停手。此时"还没写完"这件事由 stream_events 记录的
        # finish_reason 反映给接口层（节点跑在线程池里，置不了调用方可见的标记）。
        if used >= self.max_continues:
            return None
        return {"messages": [HumanMessage(content=self._instruction())], "jump_to": "model"}


def _build_middleware(cfg: dict):
    """上下文压缩：分层执行，先裁工具结果、压力还在才摘要。

    三种方式（都是框架或本仓自带的实现，不手写摘要逻辑）：
    - summary：先 PruneToolResults 裁旧工具结果，再 SummarizationMiddleware
      把较早的消息压成结构化摘要（目标 / 结论 / 文件 / 待办），保留最近 N 条。
    - clear：只裁不摘要。裁的是**状态**，所以上下文真的会变小。
    - off：只计量、只落盘，不压缩（长会话最终会撞模型窗口，由用户自己承担）。

    「先裁后摘要」是本轮修正的重点（2026-12-01）：之前 summary 与 clear 是
    elif 二选一，选了摘要就完全不裁旧工具结果，摘要器要一次性吞掉十几个大
    输出，既贵又容易压歪；而 clear 用的框架中间件只改请求不改状态，等于每步
    白裁一遍。现在按 dsh 的分层语义：prune 在 pruneAt 触发，summary 在
    compactAt 触发，后者看得到前者腾出来的空间。

    触发点统一用 tokens 而不是 fraction：fraction 依赖模型自报的窗口大小，
    和我们设置页里的预算可能不是一个数，会出现"显示 60% 却已经压缩"的怪现象。
    """
    strategy = cfg["ctx.strategy"]
    budget = int(cfg["ctx.budget"])
    compact_at = max(2000, int(budget * cfg["ctx.compactAt"]))
    prune_at = max(1000, int(budget * cfg["ctx.pruneAt"]))
    middleware: list = []

    # 前置阶段：裁旧工具结果。clear 模式下它就是主力，触发点跟着 compactAt 走。
    if strategy != "off" and cfg["ctx.prune"]:
        middleware.append(
            PruneToolResults(
                trigger=prune_at if strategy == "summary" else compact_at,
                keep=int(cfg["ctx.keepToolResults"]),
            )
        )

    if strategy == "summary":
        kwargs: dict = {
            "trigger": ("tokens", compact_at),
            "keep": ("messages", int(cfg["ctx.keepMessages"])),
            "trim_tokens_to_summarize": int(cfg["ctx.trimToSummarize"]),
        }
        custom = (cfg["ctx.summaryPrompt"] or "").strip()
        # 占位符缺失时框架 format 会抛错，宁可用默认提示词也不要让一轮直接失败
        if custom and "{messages}" in custom:
            kwargs["summary_prompt"] = custom
        middleware.append(SummarizationMiddleware(model=_build_model(cfg), **kwargs))

    # 截断续写：输出被 max_tokens 掐断时自动补一轮"继续"，最多 N 次（0 = 关闭）。
    # 放在压缩之后：续写会让消息变多，下一轮 before_model 的裁剪/摘要照常生效。
    middleware.append(ContinueOnTruncation(max_continues=int(cfg["ctx.continueMax"])))

    # 动态系统提示：基础提示 + 个性化追加 + 三层记忆。记忆按轮拼装（见
    # memory.compose），存在 ContextVar 里，工具调用多步时不会重复读盘。
    @dynamic_prompt
    def _prompt(request) -> str:  # noqa: ARG001 - 框架要求接收 ModelRequest
        block = memory.current_block()
        extra = str(cfg["prompt.append"] or "").strip()
        parts = [settings.system_prompt]
        if extra:
            parts.append(extra)
        # 技能清单（metadata-first，主流做法）：只有名字+描述，全文按需加载
        skills_block = skills.prompt_section()
        if skills_block:
            parts.append(skills_block)
        # 本地知识图谱：库存在才注入（没有库就别让模型去查一个空入口）
        graph_block = graph.prompt_section()
        if graph_block:
            parts.append(graph_block)
        # 共享资料库（文件夹树）：有条目才注入，套路同上
        lib_block = library.prompt_section()
        if lib_block:
            parts.append(lib_block)
        # 图谱库（文档图谱）：非空才注入，套路同上
        dg_block = docgraph.prompt_section()
        if dg_block:
            parts.append(dg_block)
        # 运行在哪个供应商的哪个模型上：模型自报身份时不该按训练数据臆测
        who = providers.prompt_section()
        if who:
            parts.append(who)
        # 运行环境（时间 / 工作目录 / git）：一轮算一次，存在 ContextVar 里。
        # 每步重算会让系统提示持续变化，前缀缓存全部失效。
        env_block = env_context.current_block()
        if env_block:
            parts.append(env_block)
        # 约定文件（AGENTS.md 链）：跟着目录走，换台机器 clone 就带着
        conv = instructions.prompt_section(paths.current_cwd())
        if conv:
            parts.append(conv)
        # 计划模式提示：守卫负责硬拦截，这里负责让模型知道自己处于什么状态
        if plan.is_active(permissions.current_session()):
            parts.append(
                "## 计划模式\n你处于计划模式：只读调研中，写文件与执行命令已被拒绝。\n"
                "完成调研后调用 exit_plan_mode 提交完整计划（改哪些文件、跑哪些命令、"
                "预期结果），等用户批准。"
            )
        if block:
            parts.append(block)
        # SessionStart / UserPromptSubmit hook 的 additionalContext（本轮有效，
        # 主流是注入到下一轮模型请求，而不是塞进工具结果）
        hook_ctx = hooks.turn_context().strip()
        if hook_ctx:
            parts.append("## Hook 注入的上下文\n" + hook_ctx)
        return "\n\n".join(parts)

    # 权限守卫：工具执行前统一判定（拒绝时用 ToolMessage 回给模型）。
    # 放在最后是为了包住前面所有中间件，任何一次工具调用都逃不过。
    middleware.append(permissions.build_guard())

    middleware.append(_prompt)
    return middleware


def _build_checkpointer() -> SqliteSaver:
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


def checkpointer() -> SqliteSaver:
    global _CHECKPOINTER
    if _CHECKPOINTER is None:
        with _CP_LOCK:
            if _CHECKPOINTER is None:
                _CHECKPOINTER = _build_checkpointer()
    return _CHECKPOINTER


def build_agent(cfg: dict | None = None):
    """构建编译好的 LangGraph agent。单例由 get_agent 持有。"""
    cfg = cfg or settings_store.values()
    # 配置变了就（重新）拉起 MCP 服务器；连上之后 generation 会变，下一轮自动重建
    if cfg.get("mcp.autoStart", True):
        mcp.manager.ensure()
    # MCP 与自定义工具都平铺进同一个工具表，对模型就是原生工具；
    # 被用户在设置里关掉的在这之后统一摘掉（关掉 ≠ 删除实现，能开回来）
    from . import custom_tools

    tools: list = [
        *TOOLS,
        *build_mcp_tools(),
        *custom_tools.build_custom_tools(),
    ]
    tools = custom_tools.filter_tools(tools)
    if cfg.get("agent.subagents", True):
        from . import subagent
        # 每次构建都按当前代理清单生成：新建/改名的子智能体立刻进模型的任务说明
        tools.append(subagent.make_task_tool())
    return create_agent(
        model=_build_model(cfg),
        tools=tools,
        middleware=_build_middleware(cfg),
        checkpointer=checkpointer(),
    )


def build_subagent(cfg: dict, kind: str | dict = "general-purpose"):
    """编译一个子代理：受限工具集、精简中间件。

    kind 可以是代理名字（按当前 cwd 解析）或已经解析好的 profile dict。

    与主对话的差异（对齐 Claude Code 的 Task）：
    - 没有 task 工具本身：子代理不能再派子代理，防递归（主流硬规则）
    - 不带 Summarization/ContextEditing：子代理是一次性的短任务，压缩反而丢细节
    - 权限守卫原样保留：子代理的每次工具调用一样要过审批，不能因为"看不见"
      就绕过权限——否则权限面板对子代理就是摆设
    - checkpointer 复用主对话那个实例：状态按 thread_id 隔离，连接不翻倍
    - 模型/步数/提示词都来自 profile：自定义代理与内置走同一条构建路径
    """
    from . import agents_store, subagent
    from .permissions import build_guard

    spec = kind if isinstance(kind, dict) else subagent._profile(str(kind))
    # 自定义提示词替换默认能力边界说明；为空就退回内置那两句
    boundary = spec.get("prompt") or f"你的能力边界：{spec.get('description') or ''}。"
    sub_cfg = {**cfg, "model.name": spec["model"]} if spec.get("model") else cfg

    @dynamic_prompt
    def _sub_prompt(request) -> str:  # noqa: ARG001
        return (
            f"{settings.system_prompt}\n\n"
            "你是被主智能体派出的子智能体。主智能体看不到你的过程，只能看到你最后"
            "给出的报告：把结论、依据和涉及的文件路径写清楚，不要寒暄，不要反问。\n"
            f"{boundary}"
        )

    return create_agent(
        model=_build_model(sub_cfg),
        tools=subagent._sub_tools(spec),
        middleware=[build_guard(), _sub_prompt],
        checkpointer=checkpointer(),
    )


def get_agent():
    """当前参数对应的 agent；参数变了自动重建，没变直接复用。"""
    # MCP 工具是异步连上来的：把 generation 并进指纹，工具到位后这里会重建一次
    fp = (
        f"{settings_store.fingerprint()}"
        f"|agents:{agents_store.revision()}"
        f"|mcp:{mcp.manager.generation()}"
        f"|custom:{custom_tools.revision()}"
        # 供应商配置（地址/密钥/模型清单）变了必须重建：模型客户端是构建期固定的
        f"|providers:{providers.revision()}"
    )
    agent = _CACHE["agent"]
    if agent is not None and _CACHE["fingerprint"] == fp:
        return agent
    with _CACHE_LOCK:
        if _CACHE["agent"] is None or _CACHE["fingerprint"] != fp:
            _CACHE["agent"] = build_agent()
            _CACHE["fingerprint"] = fp
        return _CACHE["agent"]


def rebuild_thread_from_events(session_id: str) -> None:
    """编辑/重新生成截断日志后，把内核（SqliteSaver）状态重建为日志投影。

    不重建的话，checkpointer 里还留着已被丢弃的消息——"前端删了，脑子没删"，
    模型下一轮仍看得见旧历史。重建原则与 derive_messages 一致：日志是唯一
    真相，投影函数只有一份。

    转换规则：
    - 用户/助手文本 part → HumanMessage / AIMessage
    - 连续的 tool part → 一组 AIMessage(tool_calls) + ToolMessage*，
      必须配对完整，否则模型 API 会因孤立 tool_call 报错
    - reasoning / data-* part 只给前端看，不进模型上下文
    - 有压缩记录时，从 keepFrom 开始取，前面换成一条摘要（见 app/compact.py）
    """
    from langchain_core.messages import ToolMessage

    from .compact import PREAMBLE

    def tool_group(parts: list[dict]) -> list:
        calls, outs = [], []
        for p in parts:
            cid = p.get("toolCallId") or f"call_{uuid.uuid4().hex[:12]}"
            args = p.get("input")
            calls.append({
                "name": p.get("toolName") or "tool",
                "args": args if isinstance(args, dict) else {},
                "id": cid,
                "type": "tool_call",
            })
            if p.get("state") == "output-error":
                content = p.get("errorText") or "执行失败"
            elif p.get("output") is not None:
                out = p["output"]
                content = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
            else:
                content = "（无输出）"
            outs.append(ToolMessage(content=str(content), tool_call_id=cid))
        return [AIMessage(content="", tool_calls=calls), *outs]

    lc: list = []
    derived = events.derive_messages(session_id)
    # 压缩边界：此前的内容由一条摘要代表。找不到边界消息（比如压缩后又被截断
    # 编辑过）就退回全量——宁可多花 token，也不能凭空丢掉整段历史。
    comp = events.compaction(session_id)
    if comp and comp.get("keepFrom"):
        idx = next((i for i, m in enumerate(derived) if m.get("id") == comp["keepFrom"]), None)
        if idx is not None:
            lc.append(HumanMessage(content=str(PREAMBLE) + str(comp.get("summary") or "")))
            derived = derived[idx:]

    for m in derived:
        parts = m.get("parts") or []
        if m["role"] == "user":
            text = "\n".join(
                p.get("text", "") for p in parts
                if isinstance(p, dict) and p.get("type") == "text"
            ).strip()
            images = [p for p in parts if isinstance(p, dict) and p.get("type") == "image"]
            if images:
                content: list[dict] = []
                if text:
                    content.append({"type": "text", "text": text})
                for p in images:
                    content.append(_image_part_to_block(
                        p, workspace=str(paths.current_cwd())
                    ))
                lc.append(HumanMessage(content=content))
            elif text:
                lc.append(HumanMessage(content=text))
            continue
        # 助手消息：连续 tool part 归成一次工具调用组，连续 text 拼正文
        run: list[dict] = []
        texts: list[str] = []

        def flush() -> None:
            nonlocal run, texts
            if run:
                lc.extend(tool_group(run))
                run = []
            if texts:
                lc.append(AIMessage(content="\n\n".join(texts)))
                texts = []

        for p in parts:
            if not isinstance(p, dict):
                continue
            ptype = str(p.get("type") or "")
            if ptype.startswith("tool-"):
                flush()
                run.append(p)
            elif ptype == "text":
                if not (p.get("text") or "").strip():
                    continue
                if run:
                    flush()
                texts.append(p["text"])
        flush()

    config = {"configurable": {"thread_id": session_id}}
    checkpointer().delete_thread(session_id)
    agent = get_agent()
    agent.update_state(config, {"messages": lc})


def _image_part_to_block(p: dict, *, workspace: str | None = None) -> dict:
    """中立 image part → 唯一的 provider 适配点（OpenAI-compatible image_url）。

    ⚠️ 能力判断已按用户特化删除（2026-11-30）：主流 dsh/ZCode 用模型能力元数据
    白名单，且明令禁止"按 modelId 猜能力"；用户明确要求"大部分模型都是多模态，
    不需要特地代码分析，通常默认多模态，次选 OCR"——所以这里**默认发图片**，
    只有 provider 明确拒绝时才由 chat 层走 OCR 降级（app/ocr.py）。
    模型名猜测（vision/vl/4o 字符串匹配）已删除：它会把 deepseek-v4.1-flash
    这类不带关键字的多模态模型误判成纯文本。
    """
    ref = p.get("image") or p.get("path") or ""
    name = p.get("name") or "图片"
    root = workspace or paths.current_cwd()
    data = media.resolve_image(root, {"path": ref}) if isinstance(ref, str) and ref else None
    if not data:
        return {"type": "text", "text": f"[图片不存在或已删除：{name}（{ref}）]"}
    media_type = p.get("mediaType") or "image/png"
    return {
        "type": "image_url",
        "image_url": {"url": media.to_data_url(data, media_type), "detail": "auto"},
    }


def to_langchain_messages(ui_messages: list[dict], *, workspace: str | None = None,
                          image_as_text: dict[str, str] | None = None) -> list:
    """AI SDK UIMessage[] → LangChain messages。

    AI SDK 发来的每条消息形如 {role, parts:[{type:'text', text:'...'}]}。
    图片 part 是中立结构 {type:'data-image', data:{image:'<工作区引用>', ...}}，
    在 _image_part_to_block 里统一转成 provider 格式；工具轨迹由服务端生成，
    不信任前端传回的工具消息。

    image_as_text（用户特化）：{图片引用: OCR 文本}——provider 拒绝图片后，
    chat 层 OCR 一遍再重发时传进来，把对应图片换成文字块。
    """
    image_as_text = image_as_text or {}
    out = []
    for m in ui_messages:
        role = m.get("role")
        parts = [p for p in m.get("parts", []) if isinstance(p, dict)]
        text = "".join(p.get("text", "") for p in parts if p.get("type") == "text")
        # AI SDK v7 自定义 data part：data-image 的 data 里是中立图片引用
        images = [
            p["data"] for p in parts
            if p.get("type") == "data-image" and isinstance(p.get("data"), dict)
        ]
        if not text and not images:
            continue
        if role == "user":
            content: list[dict] = []
            if text.strip():
                content.append({"type": "text", "text": text})
            for p in images:
                ref = str(p.get("image") or p.get("path") or "")
                if ref in image_as_text:
                    content.append({"type": "text", "text": image_as_text[ref]})
                else:
                    content.append(_image_part_to_block(p, workspace=workspace))
            # 只有一条纯文本块时用字符串（兼容既有纯文本链路）；有图片块
            # （含非视觉降级文本）时用块列表，不能把降级信息丢掉。
            plain = len(content) == 1 and content[0]["type"] == "text"
            out.append(HumanMessage(content=content[0]["text"] if plain else content))
        elif role == "assistant":
            out.append(AIMessage(content=text))
        elif role == "system":
            out.append(SystemMessage(content=text))
    return out


# 最近一次模型调用的 finish_reason（截断 = "length"/"max_tokens"）。
#
# 为什么在这里记而不是在中间件里记：LangGraph 把节点丢进 ThreadPoolExecutor，
# 而且每次调用可能换线程（实测 ThreadPoolExecutor-1_1 → -1_7），所以
# threading.local 与 ContextVar 都传不出节点。这个生成器在调用方线程里被消费，
# 由它记录"最后一次收尾是什么原因"，SSE 那头就能在同一线程读到。
_LAST_FINISH: list[str] = [""]


def last_finish_reason() -> str:
    return _LAST_FINISH[0] if _LAST_FINISH else ""


def reset_finish_reason() -> None:
    _LAST_FINISH[0] = ""


def stream_events(agent, ui_messages: list[dict], session_id: str,
                  workspace: str | None = None, image_as_text: dict[str, str] | None = None):
    """同步事件流生成器：把 LangGraph 的 stream 事件吐给上层翻译协议。

    thread_id = session_id 是生产级多轮的关键——同一会话续接，不同会话隔离。
    workspace 用于把中立图片引用读回字节（adapter 层），缺省回落当前 cwd。
    """
    # 步数上限来自设置（loop 策略）：LangGraph 默认 25 太容易撞顶，
    # 之前写死在子代理里，现在主对话也能由用户调——这是"loop 可配"里最实的一项。
    max_steps = int(settings_store.values().get("agent.maxSteps") or 120)
    config = {
        "configurable": {"thread_id": session_id},
        "recursion_limit": max(10, min(500, max_steps)),
    }
    inputs = {"messages": to_langchain_messages(ui_messages, workspace=workspace,
                                                image_as_text=image_as_text)}
    # stream_mode="messages" 产出 (chunk, meta) 二元组：
    #   chunk 是 AIMessageChunk / ToolMessage，meta 带 langgraph_node。
    # 协议翻译器靠这三类信号区分「工具调用 / 工具结果 / 文本增量」。
    for item in agent.stream(inputs, config=config, stream_mode="messages"):
        chunk = item[0] if isinstance(item, tuple) else item
        reason = provider_errors.finish_reason(chunk)
        if reason:
            _LAST_FINISH[0] = reason
        yield item
