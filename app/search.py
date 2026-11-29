"""全局搜索：任务、消息、文件、分组，一次查询一起返回。

主流对照
--------
- ZCode 的 Ctrl+K 是"命令面板"：任务、命令、文件混在一个列表里，按类型分组。
- Claude Code 的 `/resume` 搜会话，`@` 搜文件，`/` 搜命令——分成三个入口。
- Cursor 的 Ctrl+P 搜文件、Ctrl+Shift+F 搜内容、Ctrl+K 问模型。
- DSH 的 `session-query` 包只做会话检索，把"产物文件"交给 deliverables。

我们取"一个面板 + 分类型分组"：用户不需要记三个快捷键，也不需要先想清楚
"我要找的是消息还是文件"。但结果必须标明来源类型，否则点开才发现找错了。

为什么服务端搜而不是前端过滤：
消息正文在 `session_events` 里，文件在分组目录里，前端根本没有这些数据。
前端过滤只能搜标题——那是最没用的那一种搜索。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Iterable

from . import db

SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".spill", ".c4e", "dist", "build", ".next"}
TEXT_EXT = {
    ".md", ".txt", ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".csv", ".sql", ".html", ".css", ".sh", ".ps1", ".bat",
    ".java", ".go", ".rs", ".c", ".h", ".cpp", ".log", "",
}
MAX_FILE_BYTES = 1_500_000
MAX_SCANNED_FILES = 4000


def search(
    query: str,
    *,
    scopes: Iterable[str] = ("sessions", "messages", "files", "groups"),
    group_id: str | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    q = (query or "").strip()
    started = time.perf_counter()
    wanted = set(scopes)
    if not q:
        return {"query": q, "took": 0, "total": 0, "groups": [], "sources": []}

    groups: list[dict[str, Any]] = []
    if "sessions" in wanted:
        items = _sessions(q, limit)
        if items:
            groups.append({"type": "session", "label": "任务", "items": items})
    if "messages" in wanted:
        items = _messages(q, limit)
        if items:
            groups.append({"type": "message", "label": "消息", "items": items})
    if "files" in wanted:
        items = _files(q, limit, group_id)
        if items:
            groups.append({"type": "file", "label": "文件", "items": items})
    if "groups" in wanted:
        items = _groups(q, limit)
        if items:
            groups.append({"type": "group", "label": "分组", "items": items})

    total = sum(len(g["items"]) for g in groups)
    return {
        "query": q,
        "took": int((time.perf_counter() - started) * 1000),
        "total": total,
        "groups": groups,
        # 来源清单：前端用它展示"这次搜了哪些地方"，而不是让人猜
        "sources": [
            {"type": "session", "label": "任务标题", "count": _count(groups, "session")},
            {"type": "message", "label": "对话消息", "count": _count(groups, "message")},
            {"type": "file", "label": "分组文件", "count": _count(groups, "file")},
            {"type": "group", "label": "分组", "count": _count(groups, "group")},
        ],
    }


def _count(groups: list[dict[str, Any]], kind: str) -> int:
    for g in groups:
        if g["type"] == kind:
            return len(g["items"])
    return 0


def _sessions(q: str, limit: int) -> list[dict[str, Any]]:
    like = f"%{q}%"
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT s.id, s.title, s.group_id, s.updated_at, s.archived, g.name AS group_name "
            "FROM sessions s LEFT JOIN groups g ON g.id = s.group_id "
            "WHERE s.deleted = 0 AND (s.title LIKE ? OR g.name LIKE ?) "
            "ORDER BY s.updated_at DESC LIMIT ?",
            (like, like, limit),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "title": r["title"],
            "group": r["group_name"] or "未分组",
            "groupId": r["group_id"],
            "at": int(r["updated_at"] * 1000),
            "archived": bool(r["archived"]),
            "kind": "session",
        }
        for r in rows
    ]


def _messages(q: str, limit: int) -> list[dict[str, Any]]:
    """在事件日志里搜用户消息与助手正文，按会话去重后返回命中最新的几条。"""
    like = f"%{q}%"
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT e.session_id, e.type, e.payload, e.created_at, s.title, g.name AS group_name "
            "FROM session_events e JOIN sessions s ON s.id = e.session_id "
            "LEFT JOIN groups g ON g.id = s.group_id "
            "WHERE s.deleted = 0 AND e.type IN ('turn/start', 'part/text') "
            "AND json_extract(e.payload, '$.text') LIKE ? "
            "ORDER BY e.seq DESC LIMIT 120",
            (like,),
        ).fetchall()

    seen: dict[str, int] = {}
    out: list[dict[str, Any]] = []
    for r in rows:
        sid = r["session_id"]
        if seen.get(sid, 0) >= 2:  # 同一会话最多两条，避免一个长对话刷屏
            continue
        try:
            text = json.loads(r["payload"]).get("text") or ""
        except ValueError:
            continue
        out.append(
            {
                "sessionId": sid,
                "title": r["title"],
                "group": r["group_name"] or "未分组",
                "role": "我" if r["type"] == "turn/start" else "助手",
                "snippet": _snippet(text, q),
                "at": int(r["created_at"] * 1000),
                "kind": "message",
            }
        )
        seen[sid] = seen.get(sid, 0) + 1
        if len(out) >= limit:
            break
    return out


def _files(q: str, limit: int, group_id: str | None) -> list[dict[str, Any]]:
    if group_id:
        group = db.get_group(group_id)
        roots = [group] if group else []
    else:
        roots = db.list_groups()

    needle = q.lower()
    hits: list[dict[str, Any]] = []
    seen: set[str] = set()
    scanned = 0
    for group in roots:
        root = Path(group["path"])
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for name in filenames:
                if scanned >= MAX_SCANNED_FILES or len(hits) >= limit:
                    break
                path = Path(dirpath) / name
                if path.suffix.lower() not in TEXT_EXT:
                    continue
                # 默认分组的目录就是工作区根，子分组是它的子目录：
                # 不去重的话同一个文件会被两个分组各报一次。
                key = str(path.resolve()).lower()
                if key in seen:
                    continue
                seen.add(key)
                try:
                    if path.stat().st_size > MAX_FILE_BYTES:
                        continue
                    text = path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                scanned += 1
                idx = text.lower().find(needle)
                if idx < 0:
                    continue
                line = text.count("\n", 0, idx) + 1
                start = max(0, idx - 60)
                end = min(len(text), idx + len(q) + 120)
                hits.append(
                    {
                        "path": str(path.relative_to(root)).replace("\\", "/"),
                        "name": name,
                        "group": group["name"],
                        "groupId": group["id"],
                        "root": str(root),
                        "line": line,
                        "snippet": _snippet(text[start:end], q, trim=False),
                        "kind": "file",
                    }
                )
            if scanned >= MAX_SCANNED_FILES or len(hits) >= limit:
                break
        if scanned >= MAX_SCANNED_FILES or len(hits) >= limit:
            break
    return hits


def _groups(q: str, limit: int) -> list[dict[str, Any]]:
    like = f"%{q}%"
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT g.id, g.name, g.path, COUNT(s.id) AS n FROM groups g "
            "LEFT JOIN sessions s ON s.group_id = g.id AND s.deleted = 0 "
            "WHERE g.name LIKE ? OR g.path LIKE ? GROUP BY g.id ORDER BY n DESC LIMIT ?",
            (like, like, limit),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "title": r["name"],
            "path": r["path"],
            "count": int(r["n"]),
            "kind": "group",
        }
        for r in rows
    ]


def _snippet(text: str, q: str, trim: bool = True) -> str:
    """把命中词前后各留一段，前端负责高亮。"""
    raw = " ".join((text or "").split())
    idx = raw.lower().find(q.lower())
    if idx < 0:
        return raw[:160]
    start = max(0, idx - 40)
    end = min(len(raw), idx + len(q) + 90)
    out = raw[start:end]
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(raw) else ""
    if trim:
        return f"{prefix}{out}{suffix}"
    return out
