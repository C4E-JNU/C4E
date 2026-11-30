"""Hooks：在会话生命周期的固定节点执行用户配置的命令。

主流对照（源码已核对，全部是共性能力，不是我们的特化）
------------------------------------------------------
- 事件闭集：两家都取交集——SessionStart / UserPromptSubmit / PreToolUse /
  PostToolUse / Stop。ZCode 另有 PermissionRequest / PostToolUseFailure，
  dsh 另有 SubagentStart / SubagentStop，属于各自扩展，本期不做。
  ZCode: apps/zcode-cli/packages/contracts/src/hooks/index.ts:7-17
  dsh:   packages/experimental/hooks-claude-code/src/config.ts:11-19
- 配置：JSON，全局 + 项目两层；事件列表按来源**追加**而不是覆盖，
  根开关是「任一来源 enabled 即为 true」（ZCode config-merger.ts:178-204）。
- matcher 三态：空/`*` 全匹配；纯 `[A-Za-z0-9_|]` 精确名或管道分隔；
  其余走正则，非法正则静默不匹配（ZCode core/src/hooks/output.ts:98-112、
  dsh hook-protocol/src/matcher.ts:57-65，两家逐字同构）。
  UserPromptSubmit / Stop 不过滤 matcher（dsh README.md:97）。
- 输出协议：只有 exit 2 阻塞（stderr → reason）；exit 0 才解析 stdout JSON。
  字段 decision / reason / continue / stopReason / systemMessage /
  hookSpecificOutput.{hookEventName,permissionDecision,permissionDecisionReason,
  additionalContext,updatedInput}（dsh hook-protocol/src/codec.ts、ZCode
  contracts/src/hooks/index.ts:210-220）。permissionDecision 只认 allow/deny/ask。
- 合并优先级：deny/block > ask > allow，理由用空行拼接（dsh merge.ts:34-52）。
- 失败：默认 fail-open（放行），`onError: "deny"` 时仅 PreToolUse 的失败转为阻断
  （ZCode contracts/src/hooks/index.ts:29-41、core/src/hooks/runner.ts:546-575）。
- 项目 hook 必须显式信任：digest 变化即失效，每次 dispatch 前重验
  （ZCode docs/usage/09-hooks.md:57-76、workspace-hook-runtime-admission.ts）。
- 审计：hook/invoked + hook/result 成对事件，log-only 不进 UI
  （dsh hook-protocol/src/events.ts:75-104）。

与 ZCode 的差异（要明确讲，不假装一样）：
- 我们没有 pydantic 动态重建工具 schema 的接缝，`updatedInput` 只接受原参数
  的键子集并重新过权限判定，不注入新字段；
- Stop hook 的 block 记入审计与 NOTICE，但不自动续轮（ZCode 最多续 3 次），
  避免一轮 SSE 里嵌套再跑模型造成重复帧。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import events, shell
from .config import settings
from .paths import workspace_root

EVENTS: tuple[str, ...] = (
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "Stop",
)
DEFAULT_TIMEOUT_MS = 60_000  # 与 ZCode DefaultHooksRuntimeConfig 一致
MAX_OUTPUT_BYTES = 32_768
_TRUST_FILE = "hooks-trust.json"
_LITERAL = re.compile(r"^[A-Za-z0-9_|]+$")

# SessionStart / UserPromptSubmit 的 additionalContext 只在本轮有效：
# 用 ContextVar 而不是全局变量，避免并发会话串台。
_turn_context: ContextVar[str] = ContextVar("fw2_hook_context", default="")


def set_turn_context(text: str) -> Token:
    return _turn_context.set(text)


def reset_turn_context(token: Token) -> None:
    _turn_context.reset(token)


def turn_context() -> str:
    return _turn_context.get()


@dataclass
class HookDef:
    source: str          # user（全局）/ project（工作区）
    event: str
    matcher: str | None
    command: str
    timeout_ms: int
    on_error: str        # allow | deny
    enabled: bool = True
    digest: str = ""

    def public(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "event": self.event,
            "matcher": self.matcher or "",
            "command": self.command,
            "timeoutMs": self.timeout_ms,
            "onError": self.on_error,
            "digest": self.digest,
        }


@dataclass
class HookResult:
    decision: str = "allow"        # allow | ask | deny
    reason: str = ""
    additional_context: str = ""
    updated_input: dict[str, Any] | None = None
    ran: list[dict[str, Any]] = field(default_factory=list)


# ---------------- 配置发现 ----------------

def _paths() -> list[tuple[str, Path]]:
    """全局（data/hooks.json）+ 项目（工作区 .c4e/hooks.json）。项目后置，近处优先。"""
    return [
        ("user", Path(settings.sqlite_path).parent / "hooks.json"),
        ("project", workspace_root() / ".c4e" / "hooks.json"),
    ]


def _digest(h: HookDef) -> str:
    raw = json.dumps(
        {"event": h.event, "matcher": h.matcher or "", "command": h.command,
         "timeoutMs": h.timeout_ms, "onError": h.on_error},
        sort_keys=True, ensure_ascii=False,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _parse(data: Any, source: str) -> tuple[bool, int, int, list[HookDef]]:
    """兼容两种写法：`{hooks:{...}}` 包装与裸事件表（dsh config.ts:81-84）。"""
    root = data if isinstance(data, dict) else {}
    hooks_map = root.get("hooks") if isinstance(root.get("hooks"), dict) else root
    enabled = bool(hooks_map.get("enabled", False))  # 主流默认关闭
    timeout = int(hooks_map.get("timeoutMs", DEFAULT_TIMEOUT_MS) or DEFAULT_TIMEOUT_MS)
    max_bytes = int(hooks_map.get("maxOutputBytes", MAX_OUTPUT_BYTES) or MAX_OUTPUT_BYTES)
    raw_events = hooks_map.get("events") or {}
    out: list[HookDef] = []
    if not isinstance(raw_events, dict):
        return enabled, timeout, max_bytes, out
    for event in EVENTS:
        groups = raw_events.get(event) or []
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, dict):
                continue
            matcher = group.get("matcher")
            entries = group.get("hooks")
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                command = str(entry.get("command") or "").strip()
                if not command:
                    continue
                h = HookDef(
                    source=source,
                    event=event,
                    matcher=str(matcher) if matcher is not None else None,
                    command=command,
                    timeout_ms=int(entry.get("timeoutMs") or timeout),
                    on_error=str(entry.get("onError") or "allow"),
                    enabled=bool(entry.get("enabled", True)),
                )
                h.digest = _digest(h)
                out.append(h)
    return enabled, timeout, max_bytes, out


def load() -> dict[str, Any]:
    """合并两层配置：根开关 OR，事件列表追加（项目 hook 排在后面）。"""
    enabled = False
    timeout = DEFAULT_TIMEOUT_MS
    max_bytes = MAX_OUTPUT_BYTES
    hooks: list[HookDef] = []
    sources: list[dict[str, Any]] = []
    for source, path in _paths():
        if not path.is_file():
            sources.append({"source": source, "path": str(path), "exists": False})
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            sources.append({"source": source, "path": str(path), "exists": True, "error": "JSON 解析失败"})
            continue
        en, tm, mb, found = _parse(data, source)
        enabled = enabled or en
        timeout = min(timeout, tm) if found else timeout
        max_bytes = min(max_bytes, mb) if found else max_bytes
        hooks.extend(found)
        sources.append({"source": source, "path": str(path), "exists": True, "count": len(found)})
    return {
        "enabled": enabled,
        "timeoutMs": timeout,
        "maxOutputBytes": max_bytes,
        "hooks": hooks,
        "sources": sources,
    }


# ---------------- 项目 hook 信任 ----------------

def _trust_path() -> Path:
    return Path(settings.sqlite_path).parent / _TRUST_FILE


def _trust() -> dict[str, Any]:
    p = _trust_path()
    if not p.is_file():
        return {"granted": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("granted"), dict):
            return data
    except Exception:
        pass
    return {"granted": {}}


def _save_trust(data: dict[str, Any]) -> None:
    p = _trust_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def is_trusted(digest: str) -> bool:
    return digest in _trust()["granted"]


def pending() -> list[dict[str, Any]]:
    """工作区里声明了但还没批准的项目 hook。"""
    return [h.public() for h in load()["hooks"] if h.source == "project" and not is_trusted(h.digest)]


def overview(workspace: str | None = None) -> dict[str, Any]:
    cfg = load()
    hooks = cfg["hooks"]
    if workspace:
        root = str(Path(workspace).resolve())
        hooks = [h for h in hooks if h.source == "user" or str(workspace_root().resolve()) == root]
    granted = _trust()["granted"]
    return {
        "enabled": cfg["enabled"],
        "timeoutMs": cfg["timeoutMs"],
        "maxOutputBytes": cfg["maxOutputBytes"],
        "sources": cfg["sources"],
        "hooks": [h.public() for h in hooks],
        "pending": [h.public() for h in hooks if h.source == "project" and h.digest not in granted],
        "granted": [
            {**v, "digest": k} for k, v in granted.items()
        ],
    }


def review(digest: str) -> dict[str, Any] | None:
    for h in load()["hooks"]:
        if h.source == "project" and h.digest == digest:
            return h.public()
    return None


def grant(digest: str) -> dict[str, Any] | None:
    h = review(digest)
    if not h:
        return None
    data = _trust()
    data["granted"][digest] = {
        "event": h["event"], "matcher": h["matcher"], "command": h["command"],
        "grantedAt": int(time.time()),
    }
    _save_trust(data)
    return {"ok": True, "digest": digest, **h}


def revoke(digest: str) -> bool:
    data = _trust()
    if digest not in data["granted"]:
        return False
    data["granted"].pop(digest, None)
    _save_trust(data)
    return True


# ---------------- matcher（两家逐字同构） ----------------

def matches(matcher: str | None, value: str | None) -> bool:
    if not matcher or matcher == "*":
        return True
    if not value:
        return False
    if _LITERAL.fullmatch(matcher):
        return matcher.split("|") == [value] or value in matcher.split("|")
    try:
        return re.search(matcher, value) is not None
    except re.error:
        return False


# ---------------- 执行与输出协议 ----------------

def _rank(decision: str) -> int:
    return {"deny": 3, "block": 3, "ask": 2, "allow": 1, "approve": 1}.get(decision, 0)


def _merge(cur: HookResult, other: HookResult) -> HookResult:
    if _rank(other.decision) > _rank(cur.decision):
        cur.decision = "deny" if other.decision == "block" else other.decision
    if other.reason and other.reason not in cur.reason:
        cur.reason = (cur.reason + "\n\n" + other.reason).strip()
    if other.additional_context:
        cur.additional_context = (cur.additional_context + "\n\n" + other.additional_context).strip()
    if other.updated_input:
        cur.updated_input = {**(cur.updated_input or {}), **other.updated_input}
    cur.ran.extend(other.ran)
    return cur


def _parse_stdout(text: str, event: str, exit_code: int, stderr: str) -> HookResult:
    """只有 exit 2 阻塞；exit 0 才解析结构化 stdout（dsh codec.ts）。"""
    stripped = text.strip()
    if exit_code == 2:
        reason = stderr.strip() or stripped or f"{event} hook blocked execution"
        return HookResult(decision="deny", reason=reason[:2000])
    if exit_code != 0 or not stripped.startswith("{"):
        return HookResult()
    try:
        data = json.loads(stripped)
    except Exception:
        return HookResult()
    if not isinstance(data, dict):
        return HookResult()
    out = HookResult()
    top = str(data.get("decision") or "")
    if top in ("approve", "block"):
        out.decision = "allow" if top == "approve" else "deny"
    if data.get("continue") is False:
        out.decision = "deny"
    for key in ("reason", "stopReason", "systemMessage"):
        val = str(data.get(key) or "").strip()
        if val:
            out.reason = (out.reason + "\n" + val).strip()
    hso = data.get("hookSpecificOutput")
    if isinstance(hso, dict) and str(hso.get("hookEventName") or "") == event:
        perm = str(hso.get("permissionDecision") or "")
        if perm in ("allow", "deny", "ask"):
            out.decision = perm
        why = str(hso.get("permissionDecisionReason") or "").strip()
        if why:
            out.reason = (out.reason + "\n" + why).strip()
        extra = str(hso.get("additionalContext") or "").strip()
        if extra:
            out.additional_context = extra
        upd = hso.get("updatedInput")
        if isinstance(upd, dict):
            out.updated_input = upd
    top_extra = str(data.get("additionalContext") or "").strip()
    if top_extra:
        out.additional_context = (out.additional_context + "\n" + top_extra).strip()
    return out


def _execute(h: HookDef, payload: dict[str, Any], workspace: str,
             max_bytes: int) -> HookResult:
    env = shell._env()  # 复用命令工具的凭据清洗（KEY/TOKEN/SECRET 不带给 hook）
    env.update({
        "FW2_PROJECT_DIR": workspace,
        "FW2_SESSION_ID": str(payload.get("session_id") or ""),
        "CLAUDE_PROJECT_DIR": workspace,  # 兼容生态里照 Claude 约定写的 hook 脚本
        "CLAUDE_SESSION_ID": str(payload.get("session_id") or ""),
    })
    stdin = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    started = time.time()
    try:
        proc = subprocess.run(
            h.command,
            shell=True,
            cwd=workspace,
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=max(1, h.timeout_ms) / 1000,
            env=env,
        )
        out_text = proc.stdout.decode("utf-8", errors="replace")[:max_bytes]
        err_text = proc.stderr.decode("utf-8", errors="replace")[:1000]
        result = _parse_stdout(out_text, h.event, proc.returncode, err_text)
        # 非零且非 2 = hook 自身失败（ZCode HookOutcome.Failed），默认放行；
        # onError=deny 时仅 PreToolUse 转成阻断。
        failed = proc.returncode not in (0, 2)
        status = "failed" if failed else result.decision
        exit_code: int | None = proc.returncode
        error = err_text[:500] if failed else ""
    except subprocess.TimeoutExpired:
        result = HookResult()
        status = "timed_out"
        exit_code = None
        error = f"hook 超时（{h.timeout_ms}ms）"
    except Exception as exc:
        result = HookResult()
        status = "failed"
        exit_code = None
        error = str(exc)[:500]
    # 失败默认放行；onError=deny 只对 PreToolUse 收紧（ZCode 语义）
    if status in ("failed", "timed_out") and h.on_error == "deny" and h.event == "PreToolUse":
        result.decision = "deny"
        result.reason = f"PreToolUse hook 失败且 onError=deny，已阻断：{error}"
    result.ran.append({
        "invocationId": hashlib.sha1(f"{h.digest}:{time.time_ns()}".encode()).hexdigest()[:12],
        "event": h.event, "source": h.source, "matcher": h.matcher or "",
        "decision": status, "exitCode": exit_code, "error": error,
        "durationMs": int((time.time() - started) * 1000),
    })
    return result


def _audit(session_id: str, turn_id: str, records: list[dict[str, Any]]) -> None:
    for rec in records:
        events.append(session_id, turn_id, "hook/invoked", {
            "invocationId": rec["invocationId"], "event": rec["event"],
            "source": rec["source"], "matcher": rec["matcher"],
        })
        events.append(session_id, turn_id, "hook/result", {
            "invocationId": rec["invocationId"], "event": rec["event"],
            "decision": rec["decision"], "exitCode": rec["exitCode"],
            "error": rec["error"], "durationMs": rec["durationMs"],
        })


def run(event: str, session_id: str, payload: dict[str, Any],
        *, match_value: str | None = None, workspace: str | None = None,
        turn_id: str | None = None, audited: bool = True) -> HookResult:
    """跑某一个事件的所有匹配 hook，返回合并后的决定。配置未启用时直接放行。

    审计失败不影响主流程——hook 只是旁路，不能因为日志写不进去就拦住工具。
    """
    cfg = load()
    if not cfg["enabled"] or event not in EVENTS:
        return HookResult()
    root = workspace or str(workspace_root())
    granted = _trust()["granted"]
    out = HookResult()
    # UserPromptSubmit / Stop 与主流一样忽略 matcher
    subject = None if event in ("UserPromptSubmit", "Stop") else (match_value or "")
    for h in cfg["hooks"]:
        if h.event != event or not h.enabled:
            continue
        if h.source == "project" and h.digest not in granted:
            continue  # 未信任的项目 hook 直接跳过，和 ZCode 的 trust 门禁一致
        if subject is not None and not matches(h.matcher, subject):
            continue
        data = {"session_id": session_id, "hook_event_name": event, "cwd": root,
                "transcript_path": "", **payload}
        r = _execute(h, data, root, int(cfg["maxOutputBytes"]))
        _merge(out, r)
    if audited and out.ran:
        tid = turn_id or ""
        if not tid:
            tid = (events.db.running_sessions().get(session_id) or {}).get("turnId") or "turn"
        try:
            _audit(session_id, tid, out.ran)
        except Exception:
            pass
    return out


def audit(session_id: str, limit: int = 100) -> list[dict[str, Any]]:
    """从事件日志读 hook 审计，和 UI 看到的是同一份记录。"""
    out = []
    for ev in events.list_events(session_id):
        if ev["type"] in ("hook/invoked", "hook/result"):
            out.append({"seq": ev["seq"], "type": ev["type"], "at": ev["at"], **ev["payload"]})
    return out[-limit:]
