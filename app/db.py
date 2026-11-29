"""产品数据层：会话、消息、设置。

为什么不把这些塞进 LangGraph checkpoint：
- checkpoint 是**内核状态**（thread_id → 图状态），它的表结构由 LangGraph 拥有，
  升级框架就可能变；直接查它当业务表用，等于把产品绑死在框架内部实现上。
- 产品需要的是可查询、可排序、可置顶/归档的会话行，以及"刷新后过程还在"的
  消息记录——这是业务数据。两者共用同一个 SQLite 文件，但**表分开**。

对照 ZCode：packages/services/src/session/tasksDatabase/schema-v1.ts 里也是
独立建 tasks 表（id / title / pinned / archived / deleted / title_overridden /
unread_at / meta_json），而不是去读内核状态。这里是同一套语义的最小实现。

50 人规模：单文件 SQLite + WAL，读写不互斥，零外部服务。
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

from .config import settings

DDL = """
CREATE TABLE IF NOT EXISTS sessions (
    id               TEXT PRIMARY KEY,
    title            TEXT NOT NULL DEFAULT '新任务',
    workspace        TEXT,
    pinned           INTEGER NOT NULL DEFAULT 0,
    archived         INTEGER NOT NULL DEFAULT 0,
    deleted          INTEGER NOT NULL DEFAULT 0,
    title_overridden INTEGER NOT NULL DEFAULT 0,
    unread           INTEGER NOT NULL DEFAULT 0,
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id         TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    seq        INTEGER NOT NULL,
    role       TEXT NOT NULL,
    parts_json TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_session
    ON messages(session_id, seq);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS automations (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    prompt        TEXT NOT NULL,
    kind          TEXT NOT NULL DEFAULT 'daily',
    at            TEXT,
    every_minutes INTEGER,
    enabled       INTEGER NOT NULL DEFAULT 1,
    last_run      REAL,
    last_status   TEXT,
    next_run      REAL NOT NULL,
    created_at    REAL NOT NULL
);
"""


@contextmanager
def connect():
    """每次操作一个连接，用完即关；WAL 让并发读不被写阻塞。"""
    Path(settings.data_dir).mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.sqlite_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(DDL)


def _row(row: sqlite3.Row) -> dict[str, Any]:
    """库里的下划线字段 → 前端用的驼峰/毫秒时间。"""
    return {
        "id": row["id"],
        "title": row["title"],
        "workspace": row["workspace"],
        "pinned": bool(row["pinned"]),
        "archived": bool(row["archived"]),
        "unread": bool(row["unread"]),
        "created": int(row["created_at"] * 1000),
        "updated": int(row["updated_at"] * 1000),
    }


def list_sessions(archived: bool = False, q: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM sessions WHERE deleted = 0 AND archived = ?"
    args: list[Any] = [1 if archived else 0]
    if q:
        sql += " AND title LIKE ?"
        args.append(f"%{q}%")
    # 置顶优先，其次按最近活动
    sql += " ORDER BY pinned DESC, updated_at DESC"
    with connect() as conn:
        return [_row(r) for r in conn.execute(sql, args).fetchall()]


def get_session(session_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE id = ? AND deleted = 0", (session_id,)
        ).fetchone()
        return _row(row) if row else None


def create_session(title: str = "新任务", workspace: str | None = None) -> dict[str, Any]:
    sid = str(uuid.uuid4())
    now = time.time()
    with connect() as conn:
        conn.execute(
            "INSERT INTO sessions (id, title, workspace, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (sid, title.strip() or "新任务", workspace, now, now),
        )
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        return _row(row)


def update_session(
    session_id: str,
    *,
    title: str | None = None,
    pinned: bool | None = None,
    archived: bool | None = None,
) -> dict[str, Any] | None:
    sets: list[str] = []
    args: list[Any] = []
    if title is not None:
        # 手动改名后，自动标题不再覆盖它（ZCode 的 title_overridden 同一语义）
        sets += ["title = ?", "title_overridden = 1"]
        args.append(title.strip() or "新任务")
    if pinned is not None:
        sets.append("pinned = ?")
        args.append(1 if pinned else 0)
    if archived is not None:
        sets.append("archived = ?")
        args.append(1 if archived else 0)
    if not sets:
        return get_session(session_id)
    sets.append("updated_at = ?")
    args.append(time.time())
    args.append(session_id)
    with connect() as conn:
        conn.execute(f"UPDATE sessions SET {', '.join(sets)} WHERE id = ?", args)
    return get_session(session_id)


def delete_session(session_id: str) -> None:
    """软删除：保留消息，可从归档/回收里恢复；不做物理删除。"""
    with connect() as conn:
        conn.execute(
            "UPDATE sessions SET deleted = 1, updated_at = ? WHERE id = ?",
            (time.time(), session_id),
        )


def restore_session(session_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        conn.execute(
            "UPDATE sessions SET deleted = 0, archived = 0, updated_at = ? WHERE id = ?",
            (time.time(), session_id),
        )
    return get_session(session_id)


def touch_session(session_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE id = ?", (time.time(), session_id)
        )


def auto_title(session_id: str, text: str) -> None:
    """首条用户消息自动命名，但不覆盖用户手动改过的标题。"""
    clean = " ".join(text.split())
    if not clean:
        return
    with connect() as conn:
        conn.execute(
            "UPDATE sessions SET title = ?, title_overridden = 0 "
            "WHERE id = ? AND title_overridden = 0 "
            "AND (title = '新任务' OR title = '新会话' OR title = '')",
            (clean[:40], session_id),
        )


def add_message(session_id: str, role: str, parts: list[dict[str, Any]]) -> dict[str, Any]:
    mid = f"{'u' if role == 'user' else 'a'}_{uuid.uuid4().hex}"
    now = time.time()
    with connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS s FROM messages WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        seq = int(row["s"]) + 1
        conn.execute(
            "INSERT INTO messages (id, session_id, seq, role, parts_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (mid, session_id, seq, role, json.dumps(parts, ensure_ascii=False), now),
        )
    return {"id": mid, "role": role, "parts": parts}


def list_messages(session_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, role, parts_json FROM messages WHERE session_id = ? ORDER BY seq",
            (session_id,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            parts = json.loads(r["parts_json"])
        except ValueError:
            continue
        out.append({"id": r["id"], "role": r["role"], "parts": parts})
    return out


def save_settings(values: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        for k, v in values.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, json.dumps(v, ensure_ascii=False)),
            )
    return load_settings()


def load_settings() -> dict[str, Any]:
    with connect() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    out: dict[str, Any] = {}
    for r in rows:
        try:
            out[r["key"]] = json.loads(r["value"])
        except ValueError:
            continue
    return out


def insert_many(session_id: str, messages: Iterable[tuple[str, list[dict[str, Any]]]]) -> None:
    for role, parts in messages:
        add_message(session_id, role, parts)


# ---------------- 自动化（定时任务） ----------------

def _auto(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "prompt": row["prompt"],
        "kind": row["kind"],
        "at": row["at"],
        "everyMinutes": row["every_minutes"],
        "enabled": bool(row["enabled"]),
        "lastRun": int(row["last_run"] * 1000) if row["last_run"] else None,
        "lastStatus": row["last_status"],
        "nextRun": int(row["next_run"] * 1000),
        "created": int(row["created_at"] * 1000),
    }


def list_automations() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM automations ORDER BY created_at DESC").fetchall()
    return [_auto(r) for r in rows]


def create_automation(
    *, name: str, prompt: str, kind: str, at: str | None, every_minutes: int | None, next_run: float
) -> dict[str, Any]:
    aid = str(uuid.uuid4())
    now = time.time()
    with connect() as conn:
        conn.execute(
            "INSERT INTO automations (id, name, prompt, kind, at, every_minutes, next_run, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (aid, name, prompt, kind, at, every_minutes, next_run, now),
        )
        row = conn.execute("SELECT * FROM automations WHERE id = ?", (aid,)).fetchone()
    return _auto(row)


def update_automation(
    automation_id: str,
    *,
    name: str | None = None,
    prompt: str | None = None,
    kind: str | None = None,
    at: str | None = None,
    every_minutes: int | None = None,
    enabled: bool | None = None,
    next_run: float | None = None,
) -> dict[str, Any] | None:
    sets: list[str] = []
    args: list[Any] = []
    for col, val in (
        ("name", name), ("prompt", prompt), ("kind", kind), ("at", at),
        ("every_minutes", every_minutes), ("next_run", next_run),
    ):
        if val is not None:
            sets.append(f"{col} = ?")
            args.append(val)
    if enabled is not None:
        sets.append("enabled = ?")
        args.append(1 if enabled else 0)
    if not sets:
        return None
    args.append(automation_id)
    with connect() as conn:
        conn.execute(f"UPDATE automations SET {', '.join(sets)} WHERE id = ?", args)
        row = conn.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone()
    return _auto(row) if row else None


def delete_automation(automation_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM automations WHERE id = ?", (automation_id,))


def get_automation(automation_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone()
    return _auto(row) if row else None


def due_automations(now: float) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM automations WHERE enabled = 1 AND next_run <= ?", (now,)
        ).fetchall()
    return [_auto(r) for r in rows]


def mark_automation_run(automation_id: str, *, next_run: float, status: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE automations SET last_run = ?, last_status = ?, next_run = ? WHERE id = ?",
            (time.time(), status, next_run, automation_id),
        )
