"""权限与沙箱：一个工具调用"能不能跑、要不要问人"的唯一判定点。

主流对照（决定了这里的形状）
--------------------------
- DSH（DeepSeek harness）把两件独立的事拆开：
  * `SandboxMode` = 文件效果边界：`read-only` / `workspace-write` / `danger-full-access`；
  * `ApprovalPolicy` = 是否打断人：`ask` / `never`，且 `never` 时一切 ask 直接拒绝；
  * 一次授权只放行"这一次"（`allowed-once`），失败/超时一律 fail-closed。
  * 两者组合成权限预设（workspace-write + ask、danger-full-access + never）。
- Claude Code / Codex / Cursor 的权限选择器是同一套语义：只读、工作区可写、完全访问，
  外加"本次允许 / 本会话总是允许 / 拒绝"。
- ZCode 把工具审批做成 hook（`PermissionRequest`），本质也是"执行前拦截 + 问人"。

为什么不用"给每个工具写一段 if"：
工具会越来越多，审批点必须集中在一个中间件里。LangGraph 1.x 的 `wrap_tool_call`
就是官方留给这件事的接缝（DSH 的 `tools/pre-execute` 瀑布是同一位置）。
这样新增工具只需要在 `RISK` 里标一行风险等级，权限逻辑不用改。

沙箱边界在本项目里是"进程内"的：
- `read-only`：拒绝一切写盘与命令执行；
- `workspace-write`：写盘只允许落在会话所属分组目录（工具内部用 paths.resolve_in 兜底）；
- `danger-full-access`：允许绝对路径与任意命令，但仍要按审批策略问人（高风险工具）。

"沙箱"不是容器：它约束的是 Agent 自己的工具，不是给不信任代码用的内核隔离。
这一点要说清楚——把它当 Docker 用是误解。
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from langchain_core.messages import ToolMessage

from . import db, events, hooks, paths, plan, settings_store

Mode = Literal["read-only", "workspace-write", "danger-full-access"]
Policy = Literal["ask", "never"]

MODES: tuple[str, ...] = ("read-only", "workspace-write", "danger-full-access")
POLICIES: tuple[str, ...] = ("ask", "never")

# 预设：一个选择同时决定沙箱与审批，避免用户要在两个下拉框里配对
PRESETS: list[dict[str, str]] = [
    {
        "mode": "read-only", "approval": "ask", "name": "只读",
        "desc": "只能读文件和搜索；写文件、跑命令一律拒绝。适合让它先看明白再动手。",
    },
    {
        "mode": "workspace-write", "approval": "ask", "name": "工作区写入",
        "desc": "可以在当前分组文件夹里读写；跑命令和高风险操作会先问你。",
    },
    {
        "mode": "danger-full-access", "approval": "never", "name": "完全访问",
        "desc": "不做文件边界限制、也不再打断你。只在你完全信任任务时使用。",
    },
]

# 风险等级：0 只读、1 有副作用（写盘/联网）、2 可执行任意代码
RISK: dict[str, int] = {
    "calculator": 0,
    "files_read": 0,
    "read_image": 0,
    "files_list": 0,
    "files_glob": 0,
    "todo_write": 0,
    "search_grep": 0,
    "search_local": 0,
    "present_file": 0,
    "job_list": 0,
    "job_output": 0,
    "files_write": 1,
    "files_edit": 1,
    "web_search": 1,
    "web_fetch": 1,
    "code_run_python": 2,
    "shell_run": 2,
    # 电脑操控与 shell 同级：能动鼠标键盘等于能操作一切（Anthropic computer use 也走审批）
    "computer": 2,
    # 浏览器是 agent 专属实例（headless），副作用=联网导航，与 web_fetch 同级
    "browser": 1,
    # 杀进程树和 shell 同级：错杀别人的进程是真实破坏
    "job_kill": 2,
    # 技能加载是纯读，计划模式两个工具本身零副作用
    "load_skill": 0,
    # 知识图谱查询全是只读（库以 mode=ro 打开，SQL 也只放行 SELECT）：
    # 按 0 处理，只读模式下也能查——科研场景里"查文献图谱"本来就该随时可用
    "graph_schema": 0,
    "graph_search": 0,
    "graph_node": 0,
    "graph_neighbors": 0,
    "graph_query": 0,
    # 资料库：读是纯读；管理（建/删/移）会改库，按写档处理
    "library_tree": 0,
    "library_search": 0,
    "library_read": 0,
    "library_manage": 1,
    # 图谱库：读 0；save 会起后台线程写库+调模型 1；manage 改词表/删文档 1
    "dgraph_search": 0,
    "dgraph_read": 0,
    "dgraph_neighbors": 0,
    "dgraph_save": 1,
    "dgraph_manage": 1,
    # XWiki：读 1（外部网络请求），写 2（改动共享 wiki，走审批）
    "wiki_read": 1,
    "wiki_write": 2,
    "enter_plan_mode": 0,
    "exit_plan_mode": 0,
}

# 会改动磁盘的工具：只读模式必须拒绝（不是"问一下"，因为只读是硬边界）
WRITE_TOOLS = {"files_write", "files_edit"}

_session: ContextVar[str | None] = ContextVar("fw2_session", default=None)


def set_session(session_id: str | None):
    """在跑这一轮的线程里登记会话 id：工具守卫靠它读会话级策略。"""
    return _session.set(session_id)


def reset_session(token) -> None:
    _session.reset(token)


def current_session() -> str:
    return _session.get() or ""


def mode_of(session_id: str) -> str:
    return policy_of(session_id)["mode"]


def policy_of(session_id: str) -> dict[str, Any]:
    """会话级覆盖 > 全局默认。返回 mode / approval / allowTools。"""
    values = settings_store.values()
    mode = values["perm.mode"]
    approval = values["perm.approval"]
    allow: list[str] = []
    if session_id:
        row = db.get_session_policy(session_id)
        if row:
            mode = row.get("mode") or mode
            approval = row.get("approval") or approval
            allow = list(row.get("allowTools") or [])
    global_allow = [
        s.strip() for s in str(values.get("perm.allowTools") or "").split(",") if s.strip()
    ]
    merged = list(dict.fromkeys(global_allow + allow))
    return {"mode": mode, "approval": approval, "allowTools": merged}


def set_policy(
    session_id: str,
    *,
    mode: str | None = None,
    approval: str | None = None,
    allow_tools: list[str] | None = None,
) -> dict[str, Any]:
    """写会话级策略；写之前校验枚举，脏值不能让守卫失效。"""
    if mode is not None and mode not in MODES:
        raise ValueError("mode 只能是 read-only / workspace-write / danger-full-access")
    if approval is not None and approval not in POLICIES:
        raise ValueError("approval 只能是 ask / never")
    row = db.set_session_policy(session_id, mode=mode, approval=approval, allow_tools=allow_tools)
    return row


def preset_name(session_id: str) -> str:
    """当前策略对应哪个预设；不匹配任何预设时返回 custom（可展示、不可选）。"""
    p = policy_of(session_id)
    for item in PRESETS:
        if item["mode"] == p["mode"] and item["approval"] == p["approval"]:
            return item["mode"]
    return "custom"


# ---------------- 判定 ----------------

def classify(name: str) -> int:
    if name in RISK:
        return RISK[name]
    if name.startswith("custom__"):
        # 自定义工具 = 用户写的命令模板，等于"能执行任意命令"，一律按最高风险走审批
        from . import custom_tools

        return custom_tools.risk_of(name)
    if name.startswith("mcp__"):
        # MCP 工具是"外部副作用"：默认按 2 走审批，服务器配置里可显式降级
        from . import mcp as mcp_mod

        return mcp_mod.manager.risk_of(name)
    return 1


def decide(
    session_id: str,
    tool: str,
    args: dict[str, Any] | None = None,
    *,
    cwd: str | None = None,
) -> tuple[str, str]:
    """返回 ("allow" | "ask" | "deny", 理由)。

    顺序很重要：
    1. 只读是硬边界——写盘与命令直接 deny，不给"问一下"的机会；
    2. 会话/全局白名单可以跳过"ask"，但不能突破 deny（否则只读变假的）；
    3. 其余按风险等级决定是否问人。
    """
    policy = policy_of(session_id)
    mode = policy["mode"]
    risk = classify(tool)
    args = args or {}

    # 计划模式（对照 dsh plan-mode / ZCode EnterPlanMode）：先于一切放行规则。
    # 连 allowTools 白名单也拦——计划模式是"只读调研"的硬边界，不是提示词约定。
    if risk >= 1 and tool not in plan.EXEMPT and plan.is_active(session_id):
        return "deny", "计划模式中只读：完成调研后用 exit_plan_mode 提交计划，用户批准后才能执行"

    if tool in policy["allowTools"] and not (mode == "read-only" and risk >= 1):
        return "allow", "已加入允许列表"

    if mode == "read-only":
        if risk >= 1:
            return "deny", "当前是只读模式：写文件、联网、执行命令都被禁止"
        return "allow", "只读工具"

    if tool in WRITE_TOOLS:
        target = str(args.get("path") or "")
        root = Path(cwd) if cwd else paths.current_cwd()
        if mode == "workspace-write":
            if target and Path(target).is_absolute():
                return "deny", "工作区写入模式只接受相对路径"
            try:
                paths.resolve_in(root, target)
            except ValueError:
                return "deny", "目标路径在分组目录之外"
        return "allow", "写入限制在分组目录内"

    if risk >= 2:
        # 任意代码/命令：即使完全访问也按审批策略问一次（策略为 never 时会被拒）
        return "ask", "这一步会在你的机器上执行命令"

    return "allow", "常规操作"


def evaluate(
    session_id: str,
    tool: str,
    args: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """decide + 审批策略的合成判定：策略为 never 时，一切 ask 直接变 deny。

    单独抽出来是为了可测：守卫中间件只做"按判定执行"，不再自己解释策略。
    """
    verdict, reason = decide(session_id, tool, args)
    if verdict == "ask" and policy_of(session_id)["approval"] == "never":
        return "deny", f"审批策略为「从不询问」，已拒绝：{reason}"
    return verdict, reason


# ---------------- 审批：一次授权只放行一次 ----------------
# 工具在 worker 线程里跑，HTTP 请求在事件循环里跑；用 threading.Event 跨线程会合。
# 超时/异常一律按拒绝处理（fail-closed），绝不允许"没人回答就放行"。

@dataclass
class Pending:
    id: str
    session_id: str
    tool: str
    args: dict[str, Any]
    reason: str
    call_id: str
    created_at: float
    expires_at: float
    event: threading.Event = field(default_factory=threading.Event)
    outcome: str = ""
    via: str = ""

    def public(self, session_title: str = "") -> dict[str, Any]:
        return {
            "id": self.id,
            "sessionId": self.session_id,
            "sessionTitle": session_title,
            "tool": self.tool,
            "args": self.args,
            "reason": self.reason,
            "callId": self.call_id,
            "createdAt": int(self.created_at * 1000),
            "expiresAt": int(self.expires_at * 1000),
            "risk": classify(self.tool),
        }


_LOCK = threading.Lock()
_PENDING: dict[str, Pending] = {}


def request_approval(
    session_id: str,
    tool: str,
    args: dict[str, Any],
    reason: str,
    call_id: str = "",
    timeout: float | None = None,
) -> str:
    """发一次审批请求并阻塞等待。返回 allowed-once / allowed-session / rejected / timeout。"""
    if not session_id:
        return "rejected"
    cfg = settings_store.values()
    wait_for = float(timeout if timeout is not None else cfg["perm.timeout"])
    now = time.time()
    item = Pending(
        id=f"ap_{uuid.uuid4().hex[:10]}",
        session_id=session_id,
        tool=tool,
        args=_trim_args(args),
        reason=reason,
        call_id=call_id,
        created_at=now,
        expires_at=now + wait_for,
    )
    with _LOCK:
        # 同一会话只保留最新一条：模型并行调工具时，不要让人一次确认五个弹窗
        for old in [p for p in _PENDING.values() if p.session_id == session_id]:
            old.outcome = "cancelled"
            old.event.set()
            _PENDING.pop(old.id, None)
        _PENDING[item.id] = item

    events.append(
        session_id,
        _turn_id(session_id),
        "approval/asked",
        {
            "id": item.id,
            "tool": tool,
            "callId": call_id,
            "reason": reason,
            "args": item.args,
        },
    )

    got = item.event.wait(wait_for + 1)
    with _LOCK:
        _PENDING.pop(item.id, None)

    outcome = item.outcome if got else "timeout"
    if outcome == "allowed-session":
        _grant(session_id, tool)
    events.append(
        session_id,
        _turn_id(session_id),
        "approval/decided",
        {"id": item.id, "tool": tool, "outcome": outcome, "via": item.via or "timeout"},
    )
    # 对调用方只暴露两种结果：允许一次 / 没允许
    return "allowed-once" if outcome.startswith("allowed") else outcome


def _grant(session_id: str, tool: str) -> None:
    current = db.get_session_policy(session_id) or {}
    allow = list(current.get("allowTools") or [])
    if tool not in allow:
        allow.append(tool)
        db.set_session_policy(session_id, allow_tools=allow)


def resolve(approval_id: str, decision: str, via: str = "user") -> dict[str, Any]:
    """HTTP 端点调用：允许一次 / 本会话总是允许 / 拒绝。"""
    if decision not in ("allow-once", "allow-session", "deny"):
        raise ValueError("decision 只能是 allow-once / allow-session / deny")
    with _LOCK:
        item = _PENDING.get(approval_id)
        if not item:
            raise KeyError("审批已过期或已被处理")
        item.outcome = {"allow-once": "allowed-once", "allow-session": "allowed-session", "deny": "rejected"}[decision]
        item.via = via
        item.event.set()
        # 立刻从队列移除：前端下一次轮询不该再看到已经处理过的请求
        _PENDING.pop(approval_id, None)
    return {"ok": True, "id": approval_id, "decision": decision}


def pending(session_id: str | None = None, *, sweep: bool = True) -> list[dict[str, Any]]:
    now = time.time()
    with _LOCK:
        items = list(_PENDING.values())
        if sweep:
            for item in items:
                if item.expires_at <= now and not item.event.is_set():
                    item.outcome = "timeout"
                    item.via = "timeout"
                    item.event.set()
                    _PENDING.pop(item.id, None)
            items = list(_PENDING.values())
    if session_id:
        items = [i for i in items if i.session_id == session_id]
    titles = {s["id"]: s["title"] for s in db.list_sessions(archived=False)}
    items.sort(key=lambda i: i.created_at)
    return [i.public(titles.get(i.session_id, "")) for i in items]


def cancel_session(session_id: str, reason: str = "cancelled") -> int:
    """停止生成/归档时撤掉这个会话的待审批项，避免工具线程一直挂到超时。"""
    with _LOCK:
        items = [p for p in _PENDING.values() if p.session_id == session_id]
        for item in items:
            item.outcome = reason
            item.via = reason
            item.event.set()
            _PENDING.pop(item.id, None)
    return len(items)


def _trim_args(args: dict[str, Any], limit: int = 600) -> dict[str, Any]:
    """审批卡只展示关键参数，长内容截断——不要把一个文件全文塞进弹窗。"""
    out: dict[str, Any] = {}
    for k, v in (args or {}).items():
        text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        out[k] = text if len(text) <= limit else text[:limit] + "…"
    return out


def _turn_id(session_id: str) -> str:
    info = db.running_sessions().get(session_id)
    return (info or {}).get("turnId") or "turn"


def audit(session_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """审批审计：从事件日志读，和 UI 看到的是同一份记录。"""
    out: list[dict[str, Any]] = []
    for ev in events.list_events(session_id):
        if ev["type"] in ("approval/asked", "approval/decided", "permission/mode"):
            out.append({"seq": ev["seq"], "type": ev["type"], "at": ev["at"], **ev["payload"]})
    return out[-limit:]


# ---------------- 工具守卫中间件 ----------------

def build_guard():
    """返回 LangGraph 中间件：执行前判定，拒绝时用 ToolMessage 回给模型。

    为什么拒绝也要"回给模型"而不是抛异常：模型需要知道为什么没跑成，
    才能换个方式完成任务（比如先申请权限、或改成只读方案）。抛异常会让整轮失败。
    """
    from langchain.agents.middleware import wrap_tool_call

    @wrap_tool_call
    def _guard(request, handler):
        name = request.tool_call.get("name", "")
        args = request.tool_call.get("args") or {}
        call_id = request.tool_call.get("id") or ""
        sid = current_session()

        # 没有会话上下文（子智能体/测试）：按全局默认策略判，不静默放行
        verdict, reason = evaluate(sid, name, args)

        # PreToolUse hook（主流：dsh tools/pre-execute / ZCode hook-flow）：
        # hook 的 deny > ask > allow 与权限判定合并——只收紧不放宽（hook 的
        # "allow" 不等于预授权，权限策略照常执行）。updatedInput 只接受原键的
        # 子集，防止 hook 往工具参数里塞模型没同意的新字段。
        extra = ""
        if sid:
            pre = hooks.run(
                "PreToolUse", sid,
                {"tool_name": name, "tool_input": args, "tool_use_id": call_id},
                match_value=name,
            )
            if pre.decision == "deny":
                return _denied(call_id, name, pre.reason or "PreToolUse hook 已阻断", "hook-denied")
            if pre.decision == "ask":
                verdict, reason = "ask", f"{reason}；PreToolUse hook 要求审批：{pre.reason}"
            if pre.updated_input:
                safe = {k: v for k, v in pre.updated_input.items() if k in args}
                if safe:
                    args = {**args, **safe}
                    request.tool_call["args"] = args
                    verdict, reason = evaluate(sid, name, args)
            extra = pre.additional_context

        if verdict == "deny":
            return _denied(call_id, name, reason, "denied")
        if verdict == "ask":
            outcome = request_approval(sid, name, args, reason, call_id)
            if outcome != "allowed-once":
                label = {"timeout": "等待授权超时", "cancelled": "授权请求已撤销"}.get(outcome, "你拒绝了这次操作")
                return _denied(call_id, name, f"{label}（{reason}）", outcome)
        msg = handler(request)
        if sid:
            # PostToolUse：不替换工具输出，只把 additionalContext 附在结果后面
            # （ZCode hooks-runtime-contract.md:211-215 的明确语义）
            output = getattr(msg, "content", "")
            post = hooks.run(
                "PostToolUse", sid,
                {"tool_name": name, "tool_input": args, "tool_use_id": call_id,
                 "tool_response": str(output)[:4000]},
                match_value=name,
            )
            contexts = [x for x in (extra, post.additional_context) if x]
            if contexts:
                msg.content = f"{output}\n\n[hook 附加上下文] " + "\n".join(x[:4000] for x in contexts)
        return msg

    return _guard


def _denied(call_id: str, tool: str, reason: str, code: str) -> ToolMessage:
    return ToolMessage(
        content=f"权限受限：{reason}",
        tool_call_id=call_id,
        name=tool,
        status="error",
        additional_kwargs={"denied": True, "code": code},
    )
