"""共享资料库：文件夹树 + 条目 + 智能体工具。

来源判定（2026-12-01 对照主流后确定，README 关键设计 34 同步记录）：
- **搬自老项目 C4EAI 的 folder_tree.py**，不是照主流另写。主流知识库
  （Open WebUI Knowledge、Dify 数据集、Cherry Studio）全是扁平集合，
  条目一多只能靠搜索硬捞；老项目参考 WeKnora 的 wiki_folders——
  邻接表（parent_id）是唯一真相、path/depth 是写入时重算的缓存、
  每层手写 intro 供 LLM 推理导航——这套比扁平集合好，判定为"老项目 ≥ 主流"。
- 存储从 JSON 文件改为 SQLite（本项目惯例，db.py 统一管并发与 WAL）；
  老项目的「parse 解析策略」（新附件自动抽取文字供 RAG）不搬：
  本项目没有文档解析管线，条目本身就是文字（主流形态一致）。

老项目原文的防环、同层重名、深度上限、删除上移等保护逻辑逐条保留。
"""
from __future__ import annotations

import json
import struct
import time
import uuid
from typing import Any

from . import db, docgraph, docgraph_ingest

# 检索切块参数：递归分隔符 + 句边界重叠（切块函数复用 docgraph_ingest.split_long_text，
# 即图谱库已核对过 GraphRAG/llm_wiki 的那套）。块大小取 512 token：资料库条目多为
# 千字级笔记，GraphRAG 的 1200 是给整本文档的；重叠 64/512 ≈ 12.5%，略高于
# GraphRAG 的 8%（100/1200）——短文本相邻块更容易在边界丢上下文。
CHUNK_TOKENS = 512
OVERLAP_TOKENS = 64

# 深度硬上限：分组太深没有意义，且会让列目录/展示失控。
# 这是业务规则（不是防呆兜底）：LLM 或误操作都不该造出 10 层目录。
MAX_DEPTH = 5

ROOT_NOTE = "root-note"  # 「笔记」根文件夹
ROOT_DOC = "root-doc"    # 「文档」根文件夹


def _now() -> float:
    return time.time()


def _stamp(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


# ── 两个特殊根文件夹（老项目 2026-09-25 定）──────────────────
def ensure_roots() -> bool:
    """确保「笔记」「文档」两个根文件夹存在（幂等）。返回是否新建过。"""
    with db.connect() as conn:
        have = {r["id"] for r in conn.execute("SELECT id FROM library_folders")}
        missing = [rid for rid in (ROOT_NOTE, ROOT_DOC) if rid not in have]
        if not missing:
            return False
        now = _now()
        defaults = [
            (ROOT_NOTE, "笔记", "人写的总结与笔记。需要细节时由智能体按条目自行读取原文。"),
            (ROOT_DOC, "文档", "上传的文献与文档，供全文检索。"),
        ]
        for rid, name, intro in defaults:
            if rid in missing:
                conn.execute(
                    "INSERT INTO library_folders (id, name, parent_id, intro, system,"
                    " path, depth, created_at, updated_at) VALUES (?,?,?,?,1,?,0,?,?)",
                    (rid, name, "", intro, name, now, now),
                )
        _recompute(conn)
    return True


def available() -> bool:
    """资料库常在（SQLite 内建），但只有初始化过根目录才算可用。"""
    ensure_roots()
    return True


# ── 内部：物化路径重算 / 防环 ────────────────────────────────
def _recompute(conn) -> None:
    """重算所有节点的 path / depth（缓存，写入时必须刷新）。

    WeKnora 的做法：ParentID 是唯一真相，Path 每次写入重算，
    保证「显示用路径」永不漂移。
    """
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM library_folders")}
    for fid, row in rows.items():
        chain, cur, guard = [], row, 0
        while cur is not None and guard < 100:
            chain.append(cur["name"])
            pid = cur["parent_id"] or ""
            cur = rows.get(pid) if pid else None
            guard += 1
        chain.reverse()
        conn.execute(
            "UPDATE library_folders SET path=?, depth=? WHERE id=?",
            ("/".join(chain), max(0, len(chain) - 1), fid),
        )


def _is_descendant(conn, gid: str, maybe_ancestor: str) -> bool:
    """maybe_ancestor 是否等于 gid 或是 gid 的后代（用于防循环移动）。"""
    if not maybe_ancestor:
        return False
    if maybe_ancestor == gid:
        return True
    cur = conn.execute(
        "SELECT parent_id FROM library_folders WHERE id=?", (maybe_ancestor,)
    ).fetchone()
    guard = 0
    while cur is not None and guard < 100:
        pid = cur["parent_id"] or ""
        if pid == gid:
            return True
        cur = conn.execute(
            "SELECT parent_id FROM library_folders WHERE id=?", (pid,)
        ).fetchone() if pid else None
        guard += 1
    return False


def _tree_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按「树形顺序」（深度优先、同级按名称）排——不是按 path 字符串。

    按 path 字符串排会把根级节点混进子级中间，缩进文本会错乱（老项目实测）。
    """
    by_parent: dict[str, list] = {}
    for f in rows:
        by_parent.setdefault(f.get("parent_id") or "", []).append(f)
    for kids in by_parent.values():
        kids.sort(key=lambda x: x["name"])
    out, stack = [], list(reversed(by_parent.get("", [])))
    while stack:
        f = stack.pop()
        out.append(f)
        stack.extend(reversed(by_parent.get(f["id"], [])))
    seen = {f["id"] for f in out}
    out.extend(f for f in rows if f["id"] not in seen)  # 父被删但子残留的兜底
    return out


def _counts(conn) -> dict[str, int]:
    return {
        r["folder_id"] or "": r["n"]
        for r in conn.execute(
            "SELECT folder_id, COUNT(*) AS n FROM library_entries GROUP BY folder_id"
        )
    }


# ── 公开 API（工具与 HTTP 端点共用）──────────────────────────
def tree() -> dict[str, Any]:
    """整棵分组树（含 path/depth/条目数），附 tree_text 缩进版供 LLM 导航。

    entries 只带元数据（id/标题/所属夹/时间），不带正文——老项目实测教训：
    65 条正文 413KB 全塞进列表 payload，95% 是浪费；正文按需走 read_entry。
    """
    ensure_roots()
    with db.connect() as conn:
        _recompute(conn)
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM library_folders ORDER BY name"
            ).fetchall()
        ]
        counts = _counts(conn)
        entries = [
            dict(r)
            for r in conn.execute(
                "SELECT id,title,folder_id,updated_at FROM library_entries"
                " ORDER BY updated_at DESC"
            ).fetchall()
        ]
    rows = _tree_order(rows)
    lines = []
    for f in rows:
        indent = "  " * int(f.get("depth") or 0)
        intro = (f.get("intro") or "").strip()
        n = counts.get(f["id"], 0)
        lines.append(
            f"{indent}📁 {f['name']}({n})"
            + (f"  — {intro}" if intro else "")
            + f"  [id: {f['id'][:8]}]"
        )
    root_n = counts.get("", 0)
    if root_n:
        lines.append(f"🗒 根级散条({root_n})  — 未归组的条目，library_search 可直接搜到")
    return {
        "folders": rows,
        "counts": counts,
        "entries": entries,
        "tree_text": "\n".join(lines) if lines else "(暂无分组)",
    }


def create_folder(name: str, parent_id: str = "", intro: str = "") -> dict[str, Any]:
    """新建分组。parent_id 空 = 根级。"""
    name = (name or "").strip()
    if not name:
        return {"error": "分组名不能为空"}
    if "/" in name:
        return {"error": "分组名不能包含 /"}
    parent_id = (parent_id or "").strip()
    ensure_roots()
    with db.connect() as conn:
        if parent_id:
            if not conn.execute(
                "SELECT 1 FROM library_folders WHERE id=?", (parent_id,)
            ).fetchone():
                return {"error": f"父分组不存在: {parent_id}"}
            if not _depth_ok(conn, parent_id, 1):
                return {"error": f"分组层级不能超过 {MAX_DEPTH} 层"}
        if conn.execute(
            "SELECT 1 FROM library_folders WHERE parent_id=? AND name=?",
            (parent_id, name),
        ).fetchone():
            return {"error": f"同一层级下已存在分组「{name}」"}
        now = _now()
        gid = "grp-" + uuid.uuid4().hex[:12]
        conn.execute(
            "INSERT INTO library_folders (id,name,parent_id,intro,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?)",
            (gid, name, parent_id, (intro or "").strip(), now, now),
        )
        _recompute(conn)
    return {"status": "ok", "id": gid}


def _depth_ok(conn, parent_id: str, extra: int = 0) -> bool:
    row = conn.execute(
        "SELECT depth FROM library_folders WHERE id=?", (parent_id,)
    ).fetchone()
    return row is None or int(row["depth"] or 0) + extra <= MAX_DEPTH


def update_folder(group_id: str, name: str | None = None,
                  intro: str | None = None) -> dict[str, Any]:
    """改名 / 改简介（简介是用户手写的，供 LLM 推理导航）。"""
    if name is None and intro is None:
        return {"error": "name 与 intro 至少给一个"}
    if name is not None:
        name = name.strip()
        if not name:
            return {"error": "分组名不能为空"}
        if "/" in name:
            return {"error": "分组名不能包含 /"}
    with db.connect() as conn:
        g = conn.execute(
            "SELECT * FROM library_folders WHERE id=?", (group_id,)
        ).fetchone()
        if g is None:
            return {"error": f"分组不存在: {group_id}"}
        if name is not None:
            if conn.execute(
                "SELECT 1 FROM library_folders WHERE id<>? AND parent_id=? AND name=?",
                (group_id, g["parent_id"], name),
            ).fetchone():
                return {"error": f"同一层级下已存在分组「{name}」"}
            conn.execute(
                "UPDATE library_folders SET name=?, updated_at=? WHERE id=?",
                (name, _now(), group_id),
            )
        if intro is not None:
            conn.execute(
                "UPDATE library_folders SET intro=?, updated_at=? WHERE id=?",
                (intro.strip(), _now(), group_id),
            )
        _recompute(conn)
    return {"status": "ok"}


def move_group(group_id: str, new_parent_id: str = "") -> dict[str, Any]:
    """移动分组到新父（空 = 根级）。不能移到自己或自己的后代下（防成环）。"""
    new_parent_id = (new_parent_id or "").strip()
    with db.connect() as conn:
        g = conn.execute(
            "SELECT * FROM library_folders WHERE id=?", (group_id,)
        ).fetchone()
        if g is None:
            return {"error": f"分组不存在: {group_id}"}
        if new_parent_id:
            if not conn.execute(
                "SELECT 1 FROM library_folders WHERE id=?", (new_parent_id,)
            ).fetchone():
                return {"error": f"目标分组不存在: {new_parent_id}"}
            if _is_descendant(conn, group_id, new_parent_id):
                return {"error": "不能把分组移动到它自己或其子分组下"}
            if not _depth_ok(conn, new_parent_id, 1):
                return {"error": f"分组层级不能超过 {MAX_DEPTH} 层"}
        if conn.execute(
            "SELECT 1 FROM library_folders WHERE id<>? AND parent_id=? AND name=?",
            (group_id, new_parent_id, g["name"]),
        ).fetchone():
            return {"error": f"目标层级下已存在同名分组「{g['name']}」"}
        if (g["parent_id"] or "") == new_parent_id:
            return {"status": "ok", "note": "父分组未变"}
        conn.execute(
            "UPDATE library_folders SET parent_id=?, updated_at=? WHERE id=?",
            (new_parent_id, _now(), group_id),
        )
        _recompute(conn)
    return {"status": "ok"}


def delete_group(group_id: str, mode: str = "move_up") -> dict[str, Any]:
    """删除分组。

    mode="move_up"（默认）→ 子分组与组内条目上移到父级（不丢东西）
    mode="cascade"        → 连同子分组一起删；条目移到根级（永不删条目——
    分组只是分类，删分类不该删内容）。
    """
    with db.connect() as conn:
        g = conn.execute(
            "SELECT * FROM library_folders WHERE id=?", (group_id,)
        ).fetchone()
        if g is None:
            return {"error": f"分组不存在: {group_id}"}
        if g["system"]:
            return {"error": "「笔记」「文档」是系统内置的根文件夹，不能删除"}
        parent = g["parent_id"] or ""
        if mode == "cascade":
            doomed, stack = set(), [group_id]
            while stack:
                cur = stack.pop()
                if cur in doomed:
                    continue
                doomed.add(cur)
                stack.extend(
                    r["id"] for r in conn.execute(
                        "SELECT id FROM library_folders WHERE parent_id=?", (cur,)
                    )
                )
            marks = ",".join("?" * len(doomed))
            conn.execute(
                f"DELETE FROM library_folders WHERE id IN ({marks})", tuple(doomed)
            )
            conn.execute(
                f"UPDATE library_entries SET folder_id='' WHERE folder_id IN ({marks})",
                tuple(doomed),
            )
        else:
            conn.execute(
                "UPDATE library_folders SET parent_id=?, updated_at=? WHERE parent_id=?",
                (parent, _now(), group_id),
            )
            conn.execute(
                "UPDATE library_entries SET folder_id=? WHERE folder_id=?",
                (parent, group_id),
            )
            conn.execute("DELETE FROM library_folders WHERE id=?", (group_id,))
        _recompute(conn)
    return {"status": "ok", "mode": mode}


# ── 条目 ─────────────────────────────────────────────────────
def create_entry(title: str, content: str = "", folder_id: str = "") -> dict[str, Any]:
    title = (title or "").strip()
    if not title:
        return {"error": "条目标题不能为空"}
    folder_id = (folder_id or "").strip()
    ensure_roots()
    with db.connect() as conn:
        if folder_id and not conn.execute(
            "SELECT 1 FROM library_folders WHERE id=?", (folder_id,)
        ).fetchone():
            return {"error": f"分组不存在: {folder_id}"}
        now = _now()
        eid = "ent-" + uuid.uuid4().hex[:12]
        conn.execute(
            "INSERT INTO library_entries (id,folder_id,title,content,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?)",
            (eid, folder_id, title, content or "", now, now),
        )
    _reindex_entry(eid)
    return {"status": "ok", "id": eid}


def read_entry(entry_id: str) -> dict[str, Any]:
    with db.connect() as conn:
        r = conn.execute(
            "SELECT * FROM library_entries WHERE id=?", (entry_id,)
        ).fetchone()
        if r is None:
            return {"error": f"条目不存在: {entry_id}"}
        return dict(r)


def update_entry(entry_id: str, title: str | None = None,
                 content: str | None = None,
                 folder_id: str | None = None) -> dict[str, Any]:
    content_changed = False
    with db.connect() as conn:
        r = conn.execute(
            "SELECT 1 FROM library_entries WHERE id=?", (entry_id,)
        ).fetchone()
        if r is None:
            return {"error": f"条目不存在: {entry_id}"}
        if title is not None:
            if not title.strip():
                return {"error": "条目标题不能为空"}
            conn.execute(
                "UPDATE library_entries SET title=?, updated_at=? WHERE id=?",
                (title.strip(), _now(), entry_id),
            )
        if content is not None:
            content_changed = True
            conn.execute(
                "UPDATE library_entries SET content=?, updated_at=? WHERE id=?",
                (content, _now(), entry_id),
            )
        if folder_id is not None:
            folder_id = folder_id.strip()
            if folder_id and not conn.execute(
                "SELECT 1 FROM library_folders WHERE id=?", (folder_id,)
            ).fetchone():
                return {"error": f"分组不存在: {folder_id}"}
            conn.execute(
                "UPDATE library_entries SET folder_id=?, updated_at=? WHERE id=?",
                (folder_id, _now(), entry_id),
            )
    if content_changed:
        _reindex_entry(entry_id)
    return {"status": "ok"}


def delete_entry(entry_id: str) -> dict[str, Any]:
    with db.connect() as conn:
        cur = conn.execute(
            "DELETE FROM library_entries WHERE id=?", (entry_id,)
        )
        if cur.rowcount == 0:
            return {"error": f"条目不存在: {entry_id}"}
        conn.execute("DELETE FROM library_chunks WHERE entry_id=?", (entry_id,))
    return {"status": "ok"}


def list_entries(folder_id: str = "") -> dict[str, Any]:
    with db.connect() as conn:
        if folder_id:
            rows = conn.execute(
                "SELECT id,title,updated_at FROM library_entries"
                " WHERE folder_id=? ORDER BY updated_at DESC",
                (folder_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id,title,folder_id,updated_at FROM library_entries"
                " ORDER BY updated_at DESC LIMIT 200"
            ).fetchall()
    return {"count": len(rows), "entries": [dict(r) for r in rows]}


# ── 检索层：递归重叠切块 + 向量/关键词混合（用户 2026-12-02 定案）──────────
def _reindex_entry(entry_id: str) -> bool:
    """把一条条目切块入库（写入时与存量回填共用）。

    切块用 docgraph_ingest.split_long_text（递归分隔符 + 句边界重叠，Markdown
    感知）——不是老项目的整条 LIKE，也不是硬切；向量化失败留空 vec 走关键词，
    与 docgraph 同一条降级约定（结果如实标注，不假装有语义检索）。
    """
    with db.connect() as conn:
        r = conn.execute(
            "SELECT content FROM library_entries WHERE id=?", (entry_id,)
        ).fetchone()
        if r is None:
            return False
        text = r["content"] or ""
    if not text.strip():
        with db.connect() as conn:
            conn.execute("DELETE FROM library_chunks WHERE entry_id=?", (entry_id,))
        return True
    chunks = docgraph_ingest.split_long_text(
        text, chunk_tokens=CHUNK_TOKENS, overlap_tokens=OVERLAP_TOKENS
    )
    vecs: list[list[float] | None] = [None] * len(chunks)
    if chunks:
        try:
            vecs = list(docgraph.embed_texts(chunks))
        except RuntimeError:
            pass  # fastembed 不可用：块级关键词打分
    with db.connect() as conn:
        conn.execute("DELETE FROM library_chunks WHERE entry_id=?", (entry_id,))
        for i, (t, v) in enumerate(zip(chunks, vecs)):
            blob = struct.pack(f"{len(v)}f", *v) if v is not None else None
            conn.execute(
                "INSERT INTO library_chunks (entry_id,idx,text,vec,ntok)"
                " VALUES (?,?,?,?,?)",
                (entry_id, i, t, blob, docgraph_ingest._token_count(t)),
            )
    return True


def _backfill_chunks(cap: int = 50) -> int:
    """存量条目惰性回填（升级前的老条目在第一次检索时补切块，之后零开销）。

    空内容条目跳过——它们永远产生 0 块，选进来只会每次检索都白跑一遍。
    """
    with db.connect() as conn:
        rows = [
            r["id"]
            for r in conn.execute(
                "SELECT id FROM library_entries"
                " WHERE TRIM(content)<>'' AND id NOT IN"
                " (SELECT entry_id FROM library_chunks) LIMIT ?",
                (cap,),
            ).fetchall()
        ]
    n = 0
    for eid in rows:
        if _reindex_entry(eid):
            n += 1
    return n


def search(query: str, limit: int = 10) -> dict[str, Any]:
    """混合检索：块级向量召回 + 关键词降级 + LIKE 整条子串保底。

    打分归并到条目级（取该条所有块的最高分）；LIKE 字面命中恒为 1.0——
    型号、编号这类必须逐字命中的查询不靠语义模型赌运气。mode 如实标注
    hybrid / keyword，供调用方判断结果可信度（与 docgraph.search 同约定）。
    """
    q = (query or "").strip()
    if not q:
        return {"error": "query 不能为空"}
    limit = max(1, min(int(limit or 10), 50))
    _backfill_chunks()
    with db.connect() as conn:
        entries = {
            r["id"]: dict(r)
            for r in conn.execute(
                "SELECT id,folder_id,title,content,updated_at FROM library_entries"
            ).fetchall()
        }
        chunks = [
            dict(r)
            for r in conn.execute(
                "SELECT entry_id,idx,text,vec FROM library_chunks"
            ).fetchall()
        ]
    if not entries:
        return {"query": q, "mode": "none", "count": 0, "results": []}

    # eid -> (score, snippet)；LIKE 命中先铺底
    best: dict[str, tuple[float, str]] = {}
    like_ids: set[str] = set()
    like = f"%{q}%"
    for eid, e in entries.items():
        c = e["content"] or ""
        pos = c.find(q)
        if q in (e["title"] or "") or pos >= 0:
            like_ids.add(eid)
            pos = max(0, pos)
            start = max(0, pos - 60)
            best[eid] = (1.0, (c[start:start + 180].replace("\n", " ") or e["title"]))

    scored: list[tuple[float, dict]] = []
    mode = "hybrid"
    try:
        import numpy as np

        qv = np.array(docgraph.embed_texts([q])[0], dtype=np.float32)
        have = []
        for ch in chunks:
            if ch.get("vec"):
                v = np.frombuffer(ch["vec"], dtype="<f4")
                if v.size == len(qv):
                    have.append((ch, v))
        if not have:
            raise RuntimeError  # 一条向量都没有 → 整体走关键词
        mats = np.stack([v for _, v in have])
        norms = np.linalg.norm(mats, axis=1)
        norms[norms == 0] = 1
        sims = mats @ qv / (norms * (np.linalg.norm(qv) + 1e-10))
        scored = [
            (float(sims[i]), have[i][0])
            for i in np.argsort(sims)[::-1][: limit * 6]
        ]
    except (RuntimeError, ImportError):
        mode = "keyword"
        terms_q = set(docgraph._terms(q))  # CJK 2-gram 拆词（XWIKI 验证过的拆法）
        if terms_q:
            for ch in chunks:
                hit = len(terms_q & set(docgraph._terms(ch["text"])))
                if hit:
                    scored.append((min(1.0, hit / len(terms_q)), ch))
        scored.sort(key=lambda x: x[0], reverse=True)

    for score, ch in scored[:60]:
        eid = ch["entry_id"]
        if score > best.get(eid, (0.0, ""))[0]:
            best[eid] = (score, ch["text"][:180].replace("\n", " "))

    order = sorted(best.items(), key=lambda kv: kv[1][0], reverse=True)[:limit]
    results = []
    for eid, (score, snippet) in order:
        e = entries[eid]
        results.append({
            "id": eid,
            "title": e["title"],
            "folder_id": e["folder_id"],
            "score": round(float(score), 4),
            "via": "substring" if eid in like_ids else ("vector" if mode == "hybrid" else "keyword"),
            "snippet": snippet,
            "updated": _stamp(e["updated_at"]),
        })
    return {"query": q, "mode": mode, "count": len(results), "results": results}


# ── 系统提示注入（与 graph.prompt_section 同套路）─────────────
_stamp_cache: tuple[int, str, str] | None = None
_text_cache = ""


def prompt_section() -> str:
    """资料库存在时给系统提示一小段（树形导航说明）。空库返回空串。

    缓存键：条目数 + 最近更新时间（folders 变化会连带条目数不变的情况少，
    且 intro 改动走 updated_at 最大值，足够敏感）。
    """
    global _stamp_cache, _text_cache
    ensure_roots()
    with db.connect() as conn:
        nf = conn.execute("SELECT COUNT(*) n FROM library_folders").fetchone()["n"]
        ne = conn.execute("SELECT COUNT(*) n FROM library_entries").fetchone()["n"]
        last = conn.execute(
            "SELECT COALESCE(MAX(updated_at),0) m FROM library_entries"
        ).fetchone()["m"]
    if ne == 0:
        return ""
    key = (nf, str(ne), str(last))
    if _stamp_cache == key and _text_cache:
        return _text_cache
    t = tree()
    text = (
        "## 共享资料库\n"
        "本机有一个可按文件夹树组织的资料库（笔记 / 文档 + 自定义层级，"
        "每层带手写简介）。涉及用户沉淀的资料、笔记、文档时先查它，不要假设没有：\n"
        "1. `library_tree` 看整棵树（每行含条目数、简介与 id）；\n"
        f"2. `library_search(\"关键词\")` 全文检索；`library_read(id)` 读整条；\n"
        "3. `library_manage` 存入 / 修改 / 移动条目与分组（写入前先看树，别建重复分组）。\n"
        f"当前结构：\n{t['tree_text']}"
    )
    if len(text) > 2400:
        text = text[:2400] + "\n(树过长已截断，用 library_tree 看全)"
    _stamp_cache = key
    _text_cache = text
    return text


# ── 智能体工具（读 3 个 + 写 1 个，action 分发；同老项目统一入口的思路）──
from langchain_core.tools import tool  # noqa: E402


@tool
def library_tree() -> str:
    """List the whole shared library as an indented folder tree (names, entry counts, intros, ids). Call this first when the user mentions their notes/documents/library."""
    return json.dumps(tree(), ensure_ascii=False)


@tool
def library_search(query: str, limit: int = 10) -> str:
    """Hybrid search across all library entries (recursive-overlap chunk vectors + keywords, with literal substring as floor) with snippets. mode in the result tells hybrid vs keyword."""
    return json.dumps(search(query, limit), ensure_ascii=False)


@tool
def library_read(entry_id: str) -> str:
    """Read one library entry in full by its id (from library_tree / library_search)."""
    return json.dumps(read_entry(entry_id), ensure_ascii=False)


@tool
def library_manage(
    action: str,
    name: str = "",
    title: str = "",
    content: str = "",
    intro: str = "",
    folder_id: str = "",
    entry_id: str = "",
    new_parent_id: str = "",
    mode: str = "move_up",
) -> str:
    """Write operations on the shared library. Actions:
    create_folder(name, parent_id=folder_id, intro) / update_folder(entry_id=<folder id>, name/intro) /
    move_folder(entry_id=<folder id>, new_parent_id) / delete_folder(entry_id=<folder id>, mode=move_up|cascade) /
    create_entry(title, content, folder_id) / update_entry(entry_id, title/content/folder_id) /
    move_entry(entry_id, new_parent_id) / delete_entry(entry_id) / list_entries(folder_id).
    Folder deletes never delete entries (move_up lifts them to the parent, cascade moves them to root)."""
    a = (action or "").strip()
    if a == "create_folder":
        r = create_folder(name, folder_id, intro)
    elif a == "update_folder":
        r = update_folder(entry_id, name or None, intro if intro else None)
    elif a == "move_folder":
        r = move_group(entry_id, new_parent_id)
    elif a == "delete_folder":
        r = delete_group(entry_id, mode if mode in ("move_up", "cascade") else "move_up")
    elif a == "create_entry":
        r = create_entry(title, content, folder_id)
    elif a == "update_entry":
        r = update_entry(
            entry_id,
            title if title else None,
            content if content else None,
            folder_id if folder_id else None,
        )
    elif a == "move_entry":
        r = update_entry(entry_id, folder_id=new_parent_id)
    elif a == "delete_entry":
        r = delete_entry(entry_id)
    elif a == "list_entries":
        r = list_entries(folder_id)
    else:
        r = {"error": f"未知 action: {a}"}
    return json.dumps(r, ensure_ascii=False)


TOOLS = [library_tree, library_search, library_read, library_manage]

SPEC: dict[str, dict[str, str]] = {
    "library_tree": {"label": "资料库目录", "intent": "read", "hint": "文件夹树"},
    "library_search": {"label": "搜资料库", "intent": "search", "hint": "关键词"},
    "library_read": {"label": "读资料条目", "intent": "read", "hint": "条目 id"},
    "library_manage": {"label": "管理资料库", "intent": "generic", "hint": "action 分发"},
}
