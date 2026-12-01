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
import shutil
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .config import settings

DDL = """
CREATE TABLE IF NOT EXISTS groups (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    path       TEXT NOT NULL,
    color      TEXT NOT NULL DEFAULT 'gray',
    pinned     INTEGER NOT NULL DEFAULT 0,
    pin_order  INTEGER,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id               TEXT PRIMARY KEY,
    title            TEXT NOT NULL DEFAULT '新任务',
    workspace        TEXT,
    group_id         TEXT,
    pinned           INTEGER NOT NULL DEFAULT 0,
    pin_order        INTEGER,
    archived         INTEGER NOT NULL DEFAULT 0,
    deleted          INTEGER NOT NULL DEFAULT 0,
    title_overridden INTEGER NOT NULL DEFAULT 0,
    unread           INTEGER NOT NULL DEFAULT 0,
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL
);

-- 会话事件日志：产品层唯一真相（见 app/events.py）
CREATE TABLE IF NOT EXISTS session_events (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    turn_id    TEXT NOT NULL,
    type       TEXT NOT NULL,
    payload    TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_session
    ON session_events(session_id, seq);

-- 正在跑的轮次：归档/删除前要能问一句"还有活没跑完"
CREATE TABLE IF NOT EXISTS running_turns (
    session_id TEXT PRIMARY KEY,
    turn_id    TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT 'chat',
    started_at REAL NOT NULL
);

-- 老表：只作为迁移来源与兜底读，新轮次不再写入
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

-- 会话级记忆（用户备注）。全局/组内记忆是磁盘上的 .md 文件，用户能直接编辑、
-- 能进 git；只有"单次对话"这种绑在数据库行上的东西才落库。
CREATE TABLE IF NOT EXISTS memories (
    scope      TEXT NOT NULL,
    ref        TEXT NOT NULL,
    text       TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (scope, ref)
);

-- 会话级权限策略：覆盖全局默认的沙箱模式/审批策略/允许列表
CREATE TABLE IF NOT EXISTS session_policy (
    session_id  TEXT PRIMARY KEY,
    mode        TEXT,
    approval    TEXT,
    allow_tools TEXT NOT NULL DEFAULT '[]',
    updated_at  REAL NOT NULL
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

-- 共享资料库：文件夹树 + 条目。搬自老项目 C4EAI 的 folder_tree.py（用户特化，
-- 见 README 关键设计）。主流知识库（Open WebUI Knowledge / Dify 数据集）是扁平
-- 集合；这里保留 WeKnora 式层级：邻接表（parent_id）是唯一真相，path/depth 是
-- 写入时重算的缓存，每层手写 intro 供 LLM 推理导航。
CREATE TABLE IF NOT EXISTS library_folders (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    parent_id  TEXT NOT NULL DEFAULT '',
    intro      TEXT NOT NULL DEFAULT '',
    system     INTEGER NOT NULL DEFAULT 0,
    path       TEXT NOT NULL DEFAULT '',
    depth      INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS library_entries (
    id         TEXT PRIMARY KEY,
    folder_id  TEXT NOT NULL DEFAULT '',
    title      TEXT NOT NULL,
    content    TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lib_entries_folder ON library_entries(folder_id);

-- 资料库检索层：条目正文按「递归分隔符 + 句边界重叠」切块后入库（主流 RAG 的
-- 标准流水线，切块复用 docgraph_ingest.split_long_text；参数对齐 GraphRAG 的
-- overlap 比例）。vec 是块级 embedding（float32 BLOB），fastembed 不可用时留空
-- 走关键词打分——与 docgraph 同一条降级约定。条目删除时级联清块。
CREATE TABLE IF NOT EXISTS library_chunks (
    entry_id TEXT NOT NULL,
    idx      INTEGER NOT NULL,
    text     TEXT NOT NULL,
    vec      BLOB,                       -- 块级 embedding，NULL = 未向量化
    ntok     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (entry_id, idx)
);

-- 图谱库（文档图谱）：文档=节点、分类/项目=受控词表节点、关系=边。
-- 设计对齐（README 关键设计 37）：Obsidian 式文档图谱形态 + A-MEM 式自动织网
-- （向量召回候选 → LLM 精判）；GraphRAG 全文抽实体不搬（录入成本 36 倍，且
-- 实体级挖掘职责已由 TruthCross 承担）。原文档保持整体不拆，chunk 层留二期。
CREATE TABLE IF NOT EXISTS docgraph_docs (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    path       TEXT NOT NULL DEFAULT '',      -- 原文件落盘路径（空=纯文本条目）
    digest     TEXT NOT NULL DEFAULT '',      -- 内容 sha1：幂等入库，同内容不重复建
    text       TEXT NOT NULL DEFAULT '',      -- 解析出的全文（保持整体，永不因建图拆散）
    summary    TEXT NOT NULL DEFAULT '',
    keywords   TEXT NOT NULL DEFAULT '',      -- JSON array
    vector     BLOB,                          -- 文档级 embedding（float32 数组）
    status     TEXT NOT NULL DEFAULT 'ready', -- processing | ready | failed
    error      TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dg_docs_digest ON docgraph_docs(digest);

-- 受控词表：分类/项目/人物节点不靠 LLM 自由发挥（Youtu-GraphRAG 验证过的做法），
-- LLM 只能从词表里选；新节点走 docgraph_pending 提议，用户确认后才入表。
CREATE TABLE IF NOT EXISTS docgraph_nodes (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    kind       TEXT NOT NULL DEFAULT 'category', -- category | project | person | topic
    aliases    TEXT NOT NULL DEFAULT '',         -- JSON array：别名命中也算
    system     INTEGER NOT NULL DEFAULT 0,       -- 种子节点不可删（删了图谱就散了）
    created_at REAL NOT NULL
);

-- 边。related_to 按无向处理（查询时 src/dst 双向匹配，只存一个方向避免重复）；
-- belongs_to 有向：文档 → 词表节点。weight 是置信度 0~1，origin 记来源。
CREATE TABLE IF NOT EXISTS docgraph_edges (
    id         TEXT PRIMARY KEY,
    src        TEXT NOT NULL,
    dst        TEXT NOT NULL,
    kind       TEXT NOT NULL,                -- belongs_to | related_to
    weight     REAL NOT NULL DEFAULT 1.0,
    origin     TEXT NOT NULL DEFAULT 'auto', -- user | auto | llm
    created_at REAL NOT NULL,
    UNIQUE(src, dst, kind)
);
CREATE INDEX IF NOT EXISTS idx_dg_edges_src ON docgraph_edges(src);
CREATE INDEX IF NOT EXISTS idx_dg_edges_dst ON docgraph_edges(dst);

-- 待审队列：低置信边与新节点提议攒在这里，用户一键批/驳（Agent Wiki 的教训：
-- 幻觉边直接入库会复利污染；隔离待审 = 污染进不了主图）。
CREATE TABLE IF NOT EXISTS docgraph_pending (
    id         TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,                -- edge | node
    payload    TEXT NOT NULL,                -- JSON：边为 {src_title,dst,kind,weight}；节点为 {name,kind,from_doc}
    reason     TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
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
    from . import paths

    with connect() as conn:
        conn.executescript(DDL)
        # 老库升级：sessions 原本没有 group_id（分组是后加的产品能力）
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)")}
        if "group_id" not in cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN group_id TEXT")
        if "pin_order" not in cols:
            # 全局置顶序：不是每行一个 bool，而是一个跨分组的单一有序集
            conn.execute("ALTER TABLE sessions ADD COLUMN pin_order INTEGER")
        gcols = {r["name"] for r in conn.execute("PRAGMA table_info(groups)")}
        if "pin_order" not in gcols:
            conn.execute("ALTER TABLE groups ADD COLUMN pin_order INTEGER")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_group ON sessions(group_id, archived)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_pin ON sessions(pin_order)"
        )

        # 一次性迁移：分组上线前的会话全部归入「默认分组」，不让老数据变成孤儿。
        # 用 settings 标记而不是"发现 NULL 就补"，否则用户「移除分组」后会被反复挂回去。
        done = conn.execute(
            "SELECT value FROM settings WHERE key = 'group_migrated_v1'"
        ).fetchone()
        if not done:
            gid = str(uuid.uuid4())
            now = time.time()
            # 主流对齐（dsh default-workspace.ts:16）：默认分组也是平级叶子目录，
            # 不是 workspace 根——否则默认分组能看到所有其他分组的文件。
            default_dir = paths.default_group_path("默认分组")
            default_dir.mkdir(parents=True, exist_ok=True)
            conn.execute(
                "INSERT INTO groups (id, name, path, color, sort_order, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (gid, "默认分组", str(default_dir), "gray", 0, now, now),
            )
            conn.execute(
                "UPDATE sessions SET group_id = ? WHERE group_id IS NULL", (gid,)
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('group_migrated_v1', '1')"
            )

        # 一次性迁移 v2：老库里「默认分组」的 path 直接指向 workspace 根（不平级，
        # 默认分组能浏览其他分组文件）。把它的 path 和组内会话的 workspace 都改到
        # 平级目录，并把根下属于它的产物文件搬过去；其他分组目录原样不动。
        done2 = conn.execute(
            "SELECT value FROM settings WHERE key = 'group_root_fix_v2'"
        ).fetchone()
        if not done2:
            root = paths.workspace_root()
            default_dir = paths.default_group_path("默认分组")
            rows = conn.execute(
                "SELECT id FROM groups WHERE name = '默认分组' AND path = ?", (str(root),)
            ).fetchall()
            if rows:
                conn.execute(
                    "UPDATE groups SET path = ?, updated_at = ? WHERE name = '默认分组' AND path = ?",
                    (str(default_dir), time.time(), str(root)),
                )
                conn.execute(
                    "UPDATE sessions SET workspace = ? WHERE workspace = ?",
                    (str(default_dir), str(root)),
                )
                # 根下的产物文件跟着默认分组走；分组目录（其他组）与 .gitkeep 留在原地
                registered = {
                    str(Path(r["path"]).expanduser().resolve())
                    for r in conn.execute("SELECT path FROM groups").fetchall()
                }
                skip = {".c4e", ".git", ".gitkeep"}
                default_dir.mkdir(parents=True, exist_ok=True)
                for child in root.iterdir():
                    if child.name in skip:
                        continue
                    if child == default_dir:
                        continue
                    try:
                        if str(child.resolve()) in registered:
                            continue  # 其他分组的目录，不动
                    except OSError:
                        continue
                    try:
                        target = default_dir / child.name
                        if not target.exists():
                            shutil.move(str(child), str(target))
                    except OSError:
                        continue  # 被占用的文件不阻塞启动，留在根目录也可接受
                # 组内记忆/图片附件目录是默认分组的，同样搬过去
                old_c4e = root / ".c4e"
                new_c4e = default_dir / ".c4e"
                if old_c4e.is_dir() and not new_c4e.is_dir():
                    try:
                        shutil.copytree(old_c4e, new_c4e, dirs_exist_ok=True)
                    except OSError:
                        pass
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('group_root_fix_v2', '1')"
            )

    # 日志是真相：老 messages 表里的行先转成事件，之后只读派生
    from . import events

    events.migrate_from_messages()

    # 成员双校验：group_id 指向的分组必须存在，且会话 workspace 必须等于分组目录
    repair_membership()


def repair_membership() -> int:
    """修正"分组存在但 workspace 对不上"的会话，返回修正条数。

    为什么需要：会话的 cwd 来自 workspace 字段，分组目录来自 groups.path。
    两者一旦不一致（改过分组路径、老数据、手工改库），工具就会在错误的目录里
    读写，而侧栏还显示着新分组——这类"看起来对、实际错"的 bug 最难查。
    """
    with connect() as conn:
        # 1) 分组已不存在 → 退回未分组，workspace 保留（用户数据不动）
        conn.execute(
            "UPDATE sessions SET group_id = NULL "
            "WHERE group_id IS NOT NULL AND group_id NOT IN (SELECT id FROM groups)"
        )
        # 2) 分组存在但目录不一致 → 以分组为准
        cur = conn.execute(
            "UPDATE sessions SET workspace = ("
            "  SELECT g.path FROM groups g WHERE g.id = sessions.group_id"
            ") WHERE group_id IS NOT NULL AND workspace IS NOT ("
            "  SELECT g.path FROM groups g WHERE g.id = sessions.group_id"
            ")"
        )
        return int(cur.rowcount or 0)


def audit_membership() -> list[dict[str, Any]]:
    """只查不改：给 /api/status 和测试用，能直接看出数据是否自洽。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT s.id, s.group_id, s.workspace, g.path "
            "FROM sessions s LEFT JOIN groups g ON g.id = s.group_id "
            "WHERE s.group_id IS NOT NULL "
            "AND (g.id IS NULL OR s.workspace IS NOT g.path)"
        ).fetchall()
    return [
        {
            "sessionId": r["id"],
            "groupId": r["group_id"],
            "workspace": r["workspace"],
            "groupPath": r["path"],
        }
        for r in rows
    ]


def _row(row: sqlite3.Row) -> dict[str, Any]:
    """库里的下划线字段 → 前端用的驼峰/毫秒时间。"""
    return {
        "id": row["id"],
        "title": row["title"],
        "workspace": row["workspace"],
        "groupId": row["group_id"] if "group_id" in row.keys() else None,
        "pinned": bool(row["pinned"]),
        # 全局置顶序：数字越小越靠前；NULL 表示没置顶
        "pinOrder": row["pin_order"] if "pin_order" in row.keys() else None,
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
    # 置顶是一个跨分组的全局有序集（pin_order 小者在前），其余按最近活动
    sql += " ORDER BY (pin_order IS NULL), pin_order, updated_at DESC"
    with connect() as conn:
        return [_row(r) for r in conn.execute(sql, args).fetchall()]


def get_session(session_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE id = ? AND deleted = 0", (session_id,)
        ).fetchone()
        return _row(row) if row else None


def create_session(
    title: str = "新任务",
    workspace: str | None = None,
    group_id: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    # session_id 允许调用方指定：/api/chat 允许客户端带 id 进来（乐观 UI、桌面端续跑）。
    # 若这里另生成一个 uuid，事件会写到调用方的 id 下，而列表里那行永远是空任务。
    sid = session_id or str(uuid.uuid4())
    now = time.time()
    with connect() as conn:
        conn.execute(
            "INSERT INTO sessions (id, title, workspace, group_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (sid, title.strip() or "新任务", workspace, group_id, now, now),
        )
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        return _row(row)


def _pin(conn: sqlite3.Connection, table: str, row_id: str, pinned: bool) -> None:
    """置顶是全局有序集：新置顶的插到最前（pin_order 比当前最小值再小 1）。

    为什么不用 bool：多个置顶项之间要能排序、能拖动。ZCode 的 pinned 是按钮，
    DSH 的 pin 是全局有序集——产品要"置顶区里还能排序"，就得是后者。
    """
    if pinned:
        row = conn.execute(
            f"SELECT COALESCE(MIN(pin_order), 0) AS m FROM {table} WHERE pin_order IS NOT NULL"
        ).fetchone()
        conn.execute(
            f"UPDATE {table} SET pin_order = ? WHERE id = ?", (int(row["m"]) - 1, row_id)
        )
    else:
        conn.execute(f"UPDATE {table} SET pin_order = NULL WHERE id = ?", (row_id,))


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
    if archived is not None:
        sets.append("archived = ?")
        args.append(1 if archived else 0)
    with connect() as conn:
        if pinned is not None:
            sets.append("pinned = ?")
            args.append(1 if pinned else 0)
        if sets:
            sets.append("updated_at = ?")
            args.append(time.time())
            args.append(session_id)
            conn.execute(f"UPDATE sessions SET {', '.join(sets)} WHERE id = ?", args)
        if pinned is not None:
            _pin(conn, "sessions", session_id, pinned)
    return get_session(session_id)


def delete_session(session_id: str) -> None:
    """软删除：保留消息，可从归档/回收里恢复；不做物理删除。"""
    with connect() as conn:
        conn.execute(
            "UPDATE sessions SET deleted = 1, updated_at = ? WHERE id = ?",
            (time.time(), session_id),
        )


def move_session(session_id: str, group_id: str, workspace: str) -> dict[str, Any] | None:
    """把任务移到另一个分组：workspace 跟着改，工具 cwd 才是对的。"""
    with connect() as conn:
        conn.execute(
            "UPDATE sessions SET group_id = ?, workspace = ?, updated_at = ? WHERE id = ?",
            (group_id, workspace, time.time(), session_id),
        )
    return get_session(session_id)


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


# ---------------- 分组（= 项目文件夹） ----------------
# 对照 ZCode：task_groups(group_id/title/color) + task_group_members 记 workspace_path。
# 这里把"成员表"收敛成 sessions.group_id —— 一个会话只属于一个分组，
# 省掉多对多，语义和 Cursor 的"一个会话一个项目"一致。

def _group(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    return {
        "id": row["id"],
        "name": row["name"],
        "path": row["path"],
        "color": row["color"],
        "pinned": bool(row["pinned"]),
        "pinOrder": row["pin_order"] if "pin_order" in row.keys() else None,
        "order": row["sort_order"],
        "taskCount": int(row["task_count"]) if "task_count" in keys else 0,
        "created": int(row["created_at"] * 1000),
        "updated": int(row["updated_at"] * 1000),
    }


def list_groups() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT g.*, ("
            "  SELECT COUNT(*) FROM sessions s "
            "  WHERE s.group_id = g.id AND s.archived = 0 AND s.deleted = 0"
            ") AS task_count FROM groups g "
            "ORDER BY (g.pin_order IS NULL), g.pin_order, g.sort_order, g.created_at"
        ).fetchall()
    return [_group(r) for r in rows]


def get_group(group_id: str) -> dict[str, Any] | None:
    if not group_id:
        return None
    with connect() as conn:
        row = conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,)).fetchone()
    return _group(row) if row else None


def find_group_by_path(path: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM groups WHERE path = ?", (path,)).fetchone()
    return _group(row) if row else None


def group_paths() -> set[str]:
    """已注册的分组目录：文件接口只允许读这些目录（以及默认工作区内的子目录）。"""
    with connect() as conn:
        rows = conn.execute("SELECT path FROM groups").fetchall()
    return {r["path"] for r in rows}


def create_group(name: str, path: str, color: str = "gray") -> dict[str, Any]:
    gid = str(uuid.uuid4())
    now = time.time()
    with connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) AS m FROM groups"
        ).fetchone()
        order = int(row["m"]) + 1
        conn.execute(
            "INSERT INTO groups (id, name, path, color, sort_order, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (gid, name, path, color, order, now, now),
        )
        row = conn.execute("SELECT * FROM groups WHERE id = ?", (gid,)).fetchone()
    return _group(row)


def update_group(
    group_id: str,
    *,
    name: str | None = None,
    path: str | None = None,
    color: str | None = None,
    pinned: bool | None = None,
) -> dict[str, Any] | None:
    sets: list[str] = []
    args: list[Any] = []
    if name is not None:
        sets.append("name = ?")
        args.append(name.strip() or "未命名分组")
    if path is not None:
        sets.append("path = ?")
        args.append(path)
    if color is not None:
        sets.append("color = ?")
        args.append(color)
    with connect() as conn:
        if pinned is not None:
            sets.append("pinned = ?")
            args.append(1 if pinned else 0)
        if not sets:
            pass
        else:
            sets.append("updated_at = ?")
            args.append(time.time())
            args.append(group_id)
            conn.execute(f"UPDATE groups SET {', '.join(sets)} WHERE id = ?", args)
        if pinned is not None:
            _pin(conn, "groups", group_id, pinned)
    return get_group(group_id)


def delete_group(group_id: str) -> int:
    """移除分组：组内任务不删，退回「未分组」——用户数据永远不因为整理动作消失。

    退回时把会话的 workspace 复位到默认分组的平级目录（不是 workspace 根：
    那是所有分组的父目录，退回的会话会看到别的分组的文件）。
    """
    from . import paths

    root = str(paths.default_group_path("默认分组"))
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM sessions WHERE group_id = ? AND deleted = 0",
            (group_id,),
        ).fetchone()
        moved = int(row["n"])
        conn.execute(
            "UPDATE sessions SET group_id = NULL, workspace = ?, updated_at = ? "
            "WHERE group_id = ?",
            (root, time.time(), group_id),
        )
        conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
    return moved


def ensure_default_group() -> dict[str, Any]:
    """兜底分组：内部调用（聊天自动建会话、定时任务、老库迁移）没有分组时落到这里。

    产品层的「新建任务」是强制用户命名的；这里只保证系统永远有一个合法落点。
    默认分组与新建分组一样落在平级子目录（dsh default-workspace 语义），
    不再直接用 workspace 根——那是所有分组的父目录，会造成跨分组可见。
    """
    from . import paths

    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM groups ORDER BY pinned DESC, sort_order, created_at LIMIT 1"
        ).fetchone()
    if row:
        g = _group(row)
        # 目录兜底：分组记录在、磁盘目录被用户删掉时，下一轮工具要在存在的目录里读写
        try:
            Path(g["path"]).expanduser().resolve().mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return g
    default_dir = paths.default_group_path("默认分组")
    default_dir.mkdir(parents=True, exist_ok=True)
    return create_group("默认分组", str(default_dir))


def group_for_session(session_id: str) -> dict[str, Any] | None:
    s = get_session(session_id)
    if not s:
        return None
    return get_group(s.get("groupId") or "") or ensure_default_group()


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


def retitle_if_auto(session_id: str, text: str) -> None:
    """首问被编辑时同步标题：仅当标题还没被用户手动改过（title_overridden = 0）。

    主流行为（ChatGPT / LibreChat）标题都跟随对话内容更新；这里取确定性的
    做法——标题跟着首问走，用户改过就不动。
    """
    clean = " ".join(text.split())
    if not clean:
        return
    with connect() as conn:
        conn.execute(
            "UPDATE sessions SET title = ? WHERE id = ? AND title_overridden = 0",
            (clean[:40], session_id),
        )


def add_message(session_id: str, role: str, parts: list[dict[str, Any]]) -> dict[str, Any]:
    """只给"老格式"写入用（迁移/导入历史）。

    正常对话不再走这里：真相是 app/events.py 的事件日志，消息是派生的。
    保留它只是为了让 `messages` 表还能被导入工具填数据。
    """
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


def list_legacy_messages(session_id: str) -> list[dict[str, Any]]:
    """只读老表：迁移前的历史用，新轮次一律走 app/events.py 的派生。"""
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


# ---------------- 运行中的轮次 ----------------

def mark_running(session_id: str, turn_id: str, source: str = "chat") -> None:
    """登记"这一轮在跑"。

    进程内的字典在多 worker 下不可靠，所以用表；同时它也是归档前的检查依据——
    ZCode 只做了 pinned/archived 两个布尔，没有"还有活没跑完"这一层，归档一个
    正在生成的任务，用户会以为结果丢了。
    """
    with connect() as conn:
        conn.execute(
            "INSERT INTO running_turns (session_id, turn_id, source, started_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET "
            "turn_id = excluded.turn_id, source = excluded.source, "
            "started_at = excluded.started_at",
            (session_id, turn_id, source, time.time()),
        )


def clear_running(session_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM running_turns WHERE session_id = ?", (session_id,))


def is_running(session_id: str) -> bool:
    with connect() as conn:
        return (
            conn.execute(
                "SELECT 1 FROM running_turns WHERE session_id = ?", (session_id,)
            ).fetchone()
            is not None
        )


def running_sessions() -> dict[str, dict[str, Any]]:
    """session_id → 运行信息。启动时清理僵尸行，返回剩下的。"""
    with connect() as conn:
        rows = conn.execute("SELECT * FROM running_turns").fetchall()
    return {
        r["session_id"]: {
            "turnId": r["turn_id"],
            "source": r["source"],
            "startedAt": int(r["started_at"] * 1000),
        }
        for r in rows
    }


def clear_stale_running(max_age_seconds: float = 6 * 3600) -> int:
    """服务重启后残留的"运行中"记录要清掉，否则任务永远归档不了。"""
    with connect() as conn:
        cur = conn.execute(
            "DELETE FROM running_turns WHERE started_at < ?",
            (time.time() - max_age_seconds,),
        )
        return int(cur.rowcount or 0)


# ---------------- 会话级权限策略 ----------------

def get_session_policy(session_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT mode, approval, allow_tools, updated_at FROM session_policy WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    if not row:
        return None
    try:
        allow = json.loads(row["allow_tools"] or "[]")
    except ValueError:
        allow = []
    return {
        "mode": row["mode"],
        "approval": row["approval"],
        "allowTools": allow if isinstance(allow, list) else [],
        "updatedAt": int(row["updated_at"] * 1000),
    }


def set_session_policy(
    session_id: str,
    *,
    mode: str | None = None,
    approval: str | None = None,
    allow_tools: list[str] | None = None,
) -> dict[str, Any]:
    """只更新传入的字段；allow_tools 传 None 表示不动，传列表表示整体替换。"""
    cur = get_session_policy(session_id) or {"mode": None, "approval": None, "allowTools": []}
    now = time.time()
    next_mode = cur["mode"] if mode is None else mode
    next_approval = cur["approval"] if approval is None else approval
    next_allow = cur["allowTools"] if allow_tools is None else allow_tools
    with connect() as conn:
        conn.execute(
            "INSERT INTO session_policy (session_id, mode, approval, allow_tools, updated_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET "
            "mode = excluded.mode, approval = excluded.approval, "
            "allow_tools = excluded.allow_tools, updated_at = excluded.updated_at",
            (session_id, next_mode, next_approval, json.dumps(next_allow, ensure_ascii=False), now),
        )
    return get_session_policy(session_id) or {}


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


# ---------------- 记忆（会话级备注） ----------------

def get_memory(scope: str, ref: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT text, updated_at FROM memories WHERE scope = ? AND ref = ?",
            (scope, ref),
        ).fetchone()
    if not row:
        return None
    return {"text": row["text"], "updatedAt": int(row["updated_at"] * 1000)}


def set_memory(scope: str, ref: str, text: str) -> dict[str, Any]:
    now = time.time()
    with connect() as conn:
        conn.execute(
            "INSERT INTO memories (scope, ref, text, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(scope, ref) DO UPDATE SET text = excluded.text, updated_at = excluded.updated_at",
            (scope, ref, text, now),
        )
    return {"text": text, "updatedAt": int(now * 1000)}


def delete_memory(scope: str, ref: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM memories WHERE scope = ? AND ref = ?", (scope, ref))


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
