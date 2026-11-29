"""三层记忆：全局 / 组内 / 单次对话。

主流对照（决定这个模块的形态）
------------------------------
- WorkBuddy：设置里能看到「记忆」，实际是一份可读可改的 MEMORY.md；自动沉淀的是
  用户偏好与工作区约定。记忆是**文本文件**，不是黑盒向量库。
- Claude Code：CLAUDE.md 分四级（企业 / 用户 / 项目 / 本地），全部是磁盘上的文件，
  `/memory` 直接打开编辑，启动时拼进系统提示。
- Cursor：User Rules + Project Rules，同样是文本，只是编辑入口在设置里。
- DSH：session summary 走事件流，不落"记忆文件"。

共识很清楚：**记忆必须是人能看见、能改的文本，注入系统提示，而不是神秘状态**。
我们按分组模型切三层：

1. 全局记忆  data/memory/GLOBAL.md          —— 跨分组，放长期偏好与硬规则
2. 组内记忆  <分组目录>/.c4e/MEMORY.md       —— 跟着项目走，能进 git、能随文件夹搬走
3. 单次对话  memories 表（用户备注）          —— 绑在会话行上，切任务不带过去

为什么会话层落库、另两层落盘：前两层有"跟着目录走"的价值（复制项目就带走记忆），
会话层只对某个 session_id 有意义，做成文件反而会产生一堆孤儿 md。

自动记录组内进度用**规则摘要**而不是再调一次模型：每轮结束追加
`- 11-30 05:12 · 用户诉求 → 产出了哪些文件`。不花 token、不引入额外失败点，
用户也可以把自动行删掉换成自己的话。
"""
from __future__ import annotations

import time
from contextvars import ContextVar, Token
from pathlib import Path
from typing import Any

from . import context, db, events
from . import settings_store as store
from .config import settings

MEMORY_FILE = "MEMORY.md"
GROUP_DIR = ".c4e"

# 组内记忆文件自身的上限：超过就丢最旧的自动行（用户手写的头部保留）
GROUP_FILE_LIMIT = 20000

# 本轮的注入块：一轮只拼一次。模型每步工具调用都会重新走系统提示，
# 每次去读文件/查库没必要；而且同一轮内记忆变化会让前后步骤看到不同背景。
_block: ContextVar[str] = ContextVar("fw2_memory_block", default="")


def _global_path() -> Path:
    return Path(settings.data_dir) / "memory" / "GLOBAL.md"


def _group_path(root: str | Path) -> Path:
    return Path(root) / GROUP_DIR / MEMORY_FILE


def _read(path: Path) -> tuple[str, int | None, bool]:
    try:
        st = path.stat()
        return path.read_text(encoding="utf-8"), int(st.st_mtime * 1000), True
    except (OSError, UnicodeDecodeError):
        return "", None, False


def _layer_base(scope: str, ref: str, text: str, path: Path | None, updated: int | None,
                exists: bool, enabled: bool, limit: int) -> dict[str, Any]:
    """统一层结构：前端拿到它就能渲染卡片，不用知道存储细节。"""
    raw_chars = len(text)
    injected, truncated = _clip(text, limit)
    return {
        "scope": scope,
        "ref": ref,
        "text": text,
        "chars": raw_chars,
        "tokens": context.count_tokens(text),
        "path": str(path) if path else None,
        "updatedAt": updated,
        "exists": exists,
        "enabled": enabled,
        "limit": limit,
        "injectedChars": len(injected),
        "injectedTokens": context.count_tokens(injected),
        "truncated": truncated,
        "injected": injected,
    }


def _clip(text: str, limit: int) -> tuple[str, bool]:
    """超出上限保留尾部（记忆是追加写的，最近的更重要）。"""
    if limit <= 0 or len(text) <= limit:
        return text, False
    head_cut = len(text) - limit
    return f"…（前 {head_cut} 字符已省略）\n" + text[-limit:], True


def layer(scope: str, ref: str, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or store.values()
    limit = int(cfg["mem.maxChars"])

    if scope == "global":
        path = _global_path()
        text, updated, exists = _read(path)
        return _layer_base("global", "", text, path, updated, exists, cfg["mem.global"], limit)

    if scope == "group":
        group = db.get_group(ref) if ref else None
        path = _group_path(group["path"]) if group else None
        text, updated, exists = _read(path) if path else ("", None, False)
        return _layer_base("group", ref, text, path, updated, exists, cfg["mem.group"], limit)

    row = db.get_memory("session", ref) if ref else None
    text = (row or {}).get("text", "")
    updated = (row or {}).get("updatedAt")
    return _layer_base("session", ref, text, None, updated, bool(row), cfg["mem.session"], limit)


def write(scope: str, ref: str, text: str) -> dict[str, Any]:
    """写入一层记忆。文件层顺手建目录，库层用 upsert。"""
    if scope == "global":
        path = _global_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    elif scope == "group":
        group = db.get_group(ref)
        if not group:
            raise KeyError("group not found")
        path = _group_path(group["path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    elif scope == "session":
        db.set_memory("session", ref, text)
    else:
        raise KeyError(f"unknown scope: {scope}")
    return layer(scope, ref)


def clear(scope: str, ref: str) -> dict[str, Any]:
    return write(scope, ref, "")


def compose(session_id: str, group_id: str | None = None,
            cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """拼出这一轮真正注入系统提示的记忆块。空层不占位。"""
    cfg = cfg or store.values()
    layers = [
        layer("global", "", cfg),
        layer("group", group_id or "", cfg),
        layer("session", session_id, cfg),
    ]
    parts: list[str] = []
    for item in layers:
        if not item["enabled"] or not item["injected"].strip():
            continue
        if item["scope"] == "global":
            head = "## 全局记忆"
        elif item["scope"] == "group":
            group = db.get_group(group_id or "")
            head = f"## 组内记忆 · {group['name'] if group else '当前分组'}"
        else:
            head = "## 本次对话记忆"
        parts.append(f"{head}\n{item['injected'].strip()}")

    if not parts:
        return {"text": "", "tokens": 0, "chars": 0, "layers": layers}

    body = (
        "# 记忆\n"
        "以下是用户维护的长期记忆，可能已经过时。与用户当前指令冲突时，以当前指令为准；"
        "不要向用户复述这些内容，只当作背景。\n\n"
        + "\n\n".join(parts)
    )
    return {
        "text": body,
        "tokens": context.count_tokens(body),
        "chars": len(body),
        "layers": layers,
    }


def set_block(text: str) -> Token:
    return _block.set(text)


def current_block() -> str:
    return _block.get()


def reset_block(token: Token) -> None:
    _block.reset(token)


# ---------------- 自动记录组内进度 ----------------

def _one_line(text: str, limit: int = 60) -> str:
    line = " ".join((text or "").split())
    return line[:limit] + ("…" if len(line) > limit else "")


_HEADER = (
    "# 组内记忆\n\n"
    "> 这个文件是本组的长期记忆，每轮对话都会被读入。"
    "下面自动追加的行可以直接删改，也可以补充你自己的约定。\n\n"
)


def digest_turn(group: dict[str, Any], user_text: str, changed: list[dict[str, Any]],
                status: str = "ok", cfg: dict[str, Any] | None = None) -> str | None:
    """一轮结束后追加一行进度。返回写入的行，关掉开关时返回 None。"""
    cfg = cfg or store.values()
    if not cfg["mem.autoGroup"] or not group:
        return None
    if not (user_text or "").strip():
        return None

    stamp = time.strftime("%m-%d %H:%M")
    tail = "无文件改动"
    if changed:
        names = [Path(i["path"]).name for i in changed if i.get("path")]
        tail = "产出 " + "、".join(names[:4]) + (f" 等 {len(names)} 个文件" if len(names) > 4 else "")
    if status != "ok":
        tail = f"中断（{status}）" if status else "中断"

    line = f"- {stamp} · {_one_line(user_text)} → {tail}\n"
    path = _group_path(group["path"])
    text, _, exists = _read(path)
    body = text if exists else _HEADER
    body = body.rstrip("\n") + "\n\n" + line
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_trim_group_file(body), encoding="utf-8")
    return line.strip()


def _trim_group_file(text: str) -> str:
    """超长时从最旧的自动行开始丢，标题/引用/用户手写段落保留。"""
    if len(text) <= GROUP_FILE_LIMIT:
        return text
    lines = text.splitlines()
    keep: list[str] = []
    auto: list[str] = []
    for line in lines:
        (auto if line.startswith("- ") else keep).append(line)
    # 逐条丢最旧的自动行，直到落回上限
    while auto and len("\n".join(keep + auto)) > GROUP_FILE_LIMIT:
        auto.pop(0)
    return "\n".join(keep + auto).rstrip("\n") + "\n"


def session_digest(session_id: str, limit: int = 10) -> list[dict[str, Any]]:
    """会话的自动摘要：来自事件日志，不额外花钱；用于界面回顾，不重复注入。"""
    out = []
    for t in events.turns(session_id, limit=limit):
        if not t.get("text"):
            continue
        out.append(
            {
                "turnId": t["turnId"],
                "text": t["text"],
                "files": t.get("files", 0),
                "status": t.get("status") or "running",
                "at": t.get("at"),
            }
        )
    return out
