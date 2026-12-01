"""图谱库：文档图谱——文档=节点、受控词表=分类节点、关系=边。

来源判定（2026-12-02 对照主流后确定，README 关键设计 37 同步记录）
----------------------------------------------------------------
- **形态取 Obsidian**：文档保持整体、文档=节点、关系=边。用户的痛点是
  「一篇文章同时属于智能体、深度学习、组会」——文件夹树的单一 parent 装不下
  多归属，图谱里归属降级成一条 belongs_to 边，天然解决。
- **织边取 A-MEM**（NeurIPS 2025，卡片盒式自动织网）：不让 LLM 对着全库瞎猜，
  先用向量召回 top-8 候选，LLM 只精判这几对「相关吗、多相关」——候选池小，
  判断准，成本每篇一次调用。
- **成本对照（不搬 GraphRAG 全文抽取的理由）**：实测 200 篇文档 GraphRAG 要
  180 万 token / 90 分钟（每 chunk 抽实体+社区归并），本方案约 5 万 token；
  查询端 GraphRAG 全局搜索单次 33 万 token，本方案沿边走几十 token。
  且实体级挖掘职责已由 TruthCross 图谱承担，这里不做重复建设。
- **词表取 Youtu-GraphRAG**：分类节点受控，LLM 只能从词表里选；想加新节点走
  待审提议。Agent Wiki 的教训是幻觉直接入库会复利污染——低置信边和新节点
  隔离在 docgraph_pending，用户一键批驳，污染进不了主图。

工程化约定：
- 向量存 BLOB（float32），查询暴力余弦——此量级（万级以内）毫秒级，
  专门向量数据库是百万级才需要的东西（保持零外部服务惯例）；
- fastembed 不可用时自动退化关键词重叠打分（降级不阻塞入库，结果如实标注）；
- related_to 无向：只存一个方向，查询双向匹配；belongs_to 有向（文档→节点）；
- 相似度阈值 0.42 沿用老项目 bge-small-zh 实测下限（真相关通常 0.5~0.8）。
"""
from __future__ import annotations

import json
import time
import uuid
from difflib import SequenceMatcher
from typing import Any

from . import db

# 置信度 ≥ 此值自动建边，否则进待审（A-MEM 精判分数的分流线）
AUTO_CONFIDENCE = 0.75
# 向量召回候选数（精判候选池，A-MEM 同量级）
CANDIDATE_K = 8
# 向量相似度入选阈值（老项目 bge-small-zh 实测：0.3 太低，0.42 是语义相关下限）
VECTOR_THRESHOLD = 0.42
# 疑似同义节点的名字相似度线（lint 用）
DUP_NAME_RATIO = 0.82

VECTOR_THRESHOLD_ENV = ""  # 占位：未来要可配时挂 settings，不硬造环境变量


def _now() -> float:
    return time.time()


def _stamp(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


# ── 词表 ─────────────────────────────────────────────────────
SEED_NODES: list[tuple[str, str]] = [
    ("智能体", "category"),
    ("深度学习", "category"),
    ("组会", "category"),
    ("文献", "category"),
    ("仪器", "category"),
]


def ensure_vocab() -> None:
    """种子词表（幂等）。用户提过的主要归类：智能体 / 深度学习 / 组会。"""
    with db.connect() as conn:
        have = {r["name"] for r in conn.execute("SELECT name FROM docgraph_nodes")}
        now = _now()
        for name, kind in SEED_NODES:
            if name not in have:
                conn.execute(
                    "INSERT INTO docgraph_nodes (id, name, kind, aliases, system,"
                    " created_at) VALUES (?,?,?,'',1,?)",
                    ("nd-" + uuid.uuid4().hex[:12], name, kind, now),
                )


def _vocab_rows(conn) -> list[dict[str, Any]]:
    rows = []
    for r in conn.execute("SELECT * FROM docgraph_nodes ORDER BY name"):
        d = dict(r)
        try:
            d["alias_list"] = json.loads(d.get("aliases") or "[]")
        except Exception:
            d["alias_list"] = []
        rows.append(d)
    return rows


def _vocab_names() -> list[str]:
    with db.connect() as conn:
        return [r["name"] for r in conn.execute(
            "SELECT name FROM docgraph_nodes ORDER BY name")]


def _match_node(vocab: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    """词表匹配：全名 → 别名 → 包含（「深度学习基础」命中「深度学习」）。"""
    name = (name or "").strip()
    if not name:
        return None
    for v in vocab:
        if v["name"] == name:
            return v
    for v in vocab:
        if name in v["alias_list"] or name == v["name"]:
            return v
    for v in vocab:
        if len(v["name"]) >= 2 and v["name"] in name:
            return v
    return None


# ── 向量（惰性 fastembed，退化关键词）────────────────────────
_model = None
_model_failed = False


def _embedder():
    """惰性加载 bge-small-zh（老项目 vector_search.py 同款实测配置）。

    加载失败记一次全局标记：模型不存在/下载不了时所有调用方走关键词降级，
    不反复尝试拖慢请求。
    """
    global _model, _model_failed
    if _model is not None:
        return _model
    if _model_failed:
        return None
    try:
        from fastembed import TextEmbedding

        _model = TextEmbedding(model_name="BAAI/bge-small-zh-v1.5")
        return _model
    except Exception:
        _model_failed = True
        return None


def embed_texts(texts: list[str]) -> list[list[float]]:
    """批量 embedding。fastembed 不可用抛 RuntimeError，调用方决定降级。"""
    m = _embedder()
    if m is None:
        raise RuntimeError("fastembed 不可用（未安装或模型下载失败）")
    return [v.tolist() for v in m.embed(texts)]


def _terms(text: str) -> list[str]:
    """关键词降级用的拆词：ASCII 词 + CJK 2-gram（XWIKI 检索验证过的拆法）。"""
    out, buf = [], []
    for ch in text or "":
        if ch.isascii() and (ch.isalnum() or ch in "-_"):
            buf.append(ch.lower())
        else:
            if buf:
                out.append("".join(buf))
                buf = []
            if "\u4e00" <= ch <= "\u9fff":
                out.append(ch)
    if buf:
        out.append("".join(buf))
    # CJK 2-gram：单字噪声大，两字组合才接近词
    joined = "".join(c for c in (text or "") if "\u4e00" <= c <= "\u9fff")
    out.extend(joined[i : i + 2] for i in range(len(joined) - 1))
    return out


def _keyword_scores(query: str, docs: list[dict[str, Any]]) -> list[float]:
    """关键词重叠打分（降级路径）。权重：标题×3 关键词×2 摘要×1，归一到 0~1。"""
    q = set(_terms(query))
    if not q:
        return [0.0] * len(docs)
    scores = []
    for d in docs:
        t = set(_terms(d.get("title") or ""))
        k = set(_terms(d.get("keywords") or ""))
        s = set(_terms((d.get("summary") or "")))
        hit = len(q & t) * 3 + len(q & k) * 2 + len(q & s)
        scores.append(float(hit))
    mx = max(scores) or 1.0
    return [s / mx for s in scores]


def _doc_vector_text(title: str, summary: str, keywords: str) -> str:
    """文档级向量只嵌「标题 + 摘要 + 关键词」。

    不嵌全文的理由（与用户讨论定案）：整篇 2 万字压一个向量，细节被稀释、
    噪声盖过主题；标题+摘要+关键词正是文档的「主题表示」，bge 在这上面
    区分度最好。长文档细粒度检索留给二期 chunk 层（命中挂回父文档）。
    """
    return f"{title}\n{summary}\n{(keywords or '').replace(',', ' ')}"


# ── 文档 ─────────────────────────────────────────────────────
def begin_doc(title: str, text: str = "", path: str = "") -> dict[str, Any]:
    """建文档行（status=processing），解析与织边在后台线程做（ingest 模块）。

    幂等：同 digest 已存在且状态正常 → 不重复建，返回已有 id。
    """
    ensure_vocab()  # 种子词表必须先在：否则流水线把词表内分类也当新节点提议
    title = (title or "").strip()
    if not title:
        return {"error": "标题不能为空"}
    if not text.strip() and not path.strip():
        return {"error": "text 与 path 至少给一个"}
    import hashlib

    digest = hashlib.sha1((text or "").encode("utf-8") or path.encode("utf-8")).hexdigest()
    with db.connect() as conn:
        dup = conn.execute(
            "SELECT id, status FROM docgraph_docs WHERE digest=? AND status<>'failed'",
            (digest,),
        ).fetchone()
        if dup:
            return {"status": "ok", "id": dup["id"], "dup": True,
                    "detail": "相同内容已在图谱库中"}
        did = "doc-" + uuid.uuid4().hex[:12]
        now = _now()
        conn.execute(
            "INSERT INTO docgraph_docs (id, title, path, digest, text, status,"
            " created_at, updated_at) VALUES (?,?,?,?,?,'processing',?,?)",
            (did, title, path or "", digest, text or "", now, now),
        )
    return {"status": "ok", "id": did, "dup": False}


def finish_doc(doc_id: str, summary: str, keywords: list[str],
               categories: list[str], related: list[dict[str, Any]]) -> dict[str, Any]:
    """流水线终点：写摘要/关键词/向量 + 建边（见 ingest.ingest_document）。"""
    keywords = [k.strip() for k in (keywords or []) if k.strip()][:12]
    kw_json = json.dumps(keywords, ensure_ascii=False)
    try:
        vec = embed_texts([_doc_vector_text("", summary, ",".join(keywords))])[0]
        vec_blob = __import__("struct").pack(f"{len(vec)}f", *vec)
    except RuntimeError:
        vec_blob = None  # 降级：无向量，搜索走关键词路径（结果如实标注）
    with db.connect() as conn:
        doc = conn.execute("SELECT * FROM docgraph_docs WHERE id=?", (doc_id,)).fetchone()
        if doc is None:
            return {"error": f"文档不存在: {doc_id}"}
        conn.execute(
            "UPDATE docgraph_docs SET summary=?, keywords=?, vector=?,"
            " status='ready', error='', updated_at=? WHERE id=?",
            (summary or "", kw_json, vec_blob, _now(), doc_id),
        )
        vocab = _vocab_rows(conn)
        # 分类边：词表内直接建；词表外 → 待审节点提议（受控词表，不自由发挥）
        for cat in categories or []:
            cat = (cat or "").strip()
            if not cat:
                continue
            node = _match_node(vocab, cat)
            if node:
                _link(conn, doc_id, node["id"], "belongs_to", 1.0, "auto")
            else:
                _add_pending(conn, "node",
                             {"name": cat, "kind": "category", "from_doc": doc["title"]},
                             f"LLM 在《{doc['title']}》提议新分类「{cat}」，词表里没有")
        # 相关边：LLM 精判结果 {id, confidence, reason} 列表
        for r in related or []:
            weight = max(0.0, min(1.0, float(r.get("confidence") or 0)))
            if weight >= AUTO_CONFIDENCE:
                _link(conn, doc_id, r["id"], "related_to", weight, "llm")
            elif weight >= 0.3:
                _add_pending(conn, "edge",
                             {"doc_id": doc_id, "dst": r["id"], "kind": "related_to",
                              "weight": weight},
                             (r.get("reason") or "")[:200])
    return {"status": "ok", "id": doc_id, "vector": vec_blob is not None}


def fail_doc(doc_id: str, error: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "UPDATE docgraph_docs SET status='failed', error=?, updated_at=? WHERE id=?",
            (error[:500], _now(), doc_id),
        )


def sweep_stuck(max_age_s: int = 1800) -> int:
    """清扫 processing 僵尸：进程重启会让守护线程消失，状态永远挂在 processing。

    llm_wiki 用持久化队列 + 崩溃恢复；单机单用户场景用时间戳判定即可——
    超过 30 分钟仍 processing 视为线程已死，标 failed 让用户重试。
    返回清扫条数。"""
    cutoff = _now() - max_age_s
    with db.connect() as conn:
        cur = conn.execute(
            "UPDATE docgraph_docs SET status='failed',"
            " error='入库线程中断（进程重启或超时），请重新保存一次'"
            " WHERE status='processing' AND updated_at<?", (cutoff,))
        return cur.rowcount


def get_doc(doc_id: str, with_text: bool = False) -> dict[str, Any]:
    with db.connect() as conn:
        r = conn.execute("SELECT * FROM docgraph_docs WHERE id=?", (doc_id,)).fetchone()
        if r is None:
            return {"error": f"文档不存在: {doc_id}"}
        d = dict(r)
        if not with_text:
            d.pop("text", None)
        return d


def delete_doc(doc_id: str) -> dict[str, Any]:
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM docgraph_docs WHERE id=?", (doc_id,))
        if cur.rowcount == 0:
            return {"error": f"文档不存在: {doc_id}"}
        conn.execute("DELETE FROM docgraph_edges WHERE src=? OR dst=?", (doc_id, doc_id))
    return {"status": "ok"}


def list_docs(limit: int = 200) -> dict[str, Any]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, title, path, summary, keywords, status, error, updated_at"
            " FROM docgraph_docs ORDER BY updated_at DESC LIMIT ?",
            (max(1, min(limit, 500)),),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["keyword_list"] = json.loads(d.pop("keywords") or "[]")
        except Exception:
            d["keyword_list"] = []
        d["updated"] = _stamp(d.pop("updated_at"))
        out.append(d)
    return {"count": len(out), "docs": out}


# ── 边与邻域 ─────────────────────────────────────────────────
def _link(conn, src: str, dst: str, kind: str, weight: float, origin: str) -> dict[str, Any]:
    """建边（去重：related_to 双向都查；UNIQUE(src,dst,kind) 兜底并发）。"""
    if src == dst:
        return {"error": "自环边没有意义"}
    ok_src = conn.execute(
        "SELECT 1 FROM docgraph_docs WHERE id=? UNION ALL SELECT 1 FROM docgraph_nodes WHERE id=?",
        (src, src),
    ).fetchone()
    ok_dst = conn.execute(
        "SELECT 1 FROM docgraph_docs WHERE id=? UNION ALL SELECT 1 FROM docgraph_nodes WHERE id=?",
        (dst, dst),
    ).fetchone()
    if not ok_src or not ok_dst:
        return {"error": "边的端点不存在"}
    if kind == "belongs_to":
        # 有向约束：belongs_to 必须是 文档 → 词表节点
        if not conn.execute("SELECT 1 FROM docgraph_nodes WHERE id=?", (dst,)).fetchone():
            return {"error": "belongs_to 的目标必须是词表节点"}
        dup = conn.execute(
            "SELECT 1 FROM docgraph_edges WHERE src=? AND dst=? AND kind='belongs_to'",
            (src, dst),
        ).fetchone()
    else:
        a, b = sorted([src, dst])
        dup = conn.execute(
            "SELECT 1 FROM docgraph_edges WHERE kind='related_to'"
            " AND ((src=? AND dst=?) OR (src=? AND dst=?))",
            (a, b, b, a),
        ).fetchone()
    if dup:
        return {"status": "ok", "note": "边已存在"}
    conn.execute(
        "INSERT INTO docgraph_edges (id, src, dst, kind, weight, origin, created_at)"
        " VALUES (?,?,?,?,?,?,?)",
        ("eg-" + uuid.uuid4().hex[:12], src, dst, kind,
         max(0.0, min(1.0, float(weight))), origin, _now()),
    )
    return {"status": "ok"}


def _add_pending(conn, kind: str, payload: dict[str, Any], reason: str) -> str:
    # 去重：同名节点提议 / 同一条边提议不重复排队（LLM 一次会提好几个）
    if kind == "node":
        name = str(payload.get("name") or "")
        have = conn.execute(
            "SELECT 1 FROM docgraph_pending WHERE kind='node'"
            " AND json_extract(payload,'$.name')=?", (name,)).fetchone()
        if have:
            return ""
    else:
        doc_id, dst = str(payload.get("doc_id") or ""), str(payload.get("dst") or "")
        have = conn.execute(
            "SELECT 1 FROM docgraph_pending WHERE kind='edge'"
            " AND json_extract(payload,'$.doc_id')=? AND json_extract(payload,'$.dst')=?",
            (doc_id, dst)).fetchone()
        if have:
            return ""
    pid = "pd-" + uuid.uuid4().hex[:12]
    conn.execute(
        "INSERT INTO docgraph_pending (id, kind, payload, reason, created_at)"
        " VALUES (?,?,?,?,?)",
        (pid, kind, json.dumps(payload, ensure_ascii=False), reason[:300], _now()),
    )
    return pid


def neighbors(doc_id: str, depth: int = 1) -> dict[str, Any]:
    """沿边走（无向）：返回经过的文档/节点与边。depth 上限 3（多跳够用且可控）。"""
    depth = max(1, min(int(depth or 1), 3))
    with db.connect() as conn:
        docs = {r["id"]: dict(r) for r in conn.execute(
            "SELECT id, title, summary, keywords, status FROM docgraph_docs")}
        nodes = {r["id"]: dict(r) for r in conn.execute(
            "SELECT id, name, kind FROM docgraph_nodes")}
        edges = [dict(r) for r in conn.execute("SELECT * FROM docgraph_edges")]
    adj: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for e in edges:
        adj.setdefault(e["src"], []).append((e["dst"], e))
        if e["kind"] == "related_to":  # 无向边补反向
            adj.setdefault(e["dst"], []).append((e["src"], e))
    seen, visited_edges, frontier = {doc_id}, [], [doc_id]
    for _ in range(depth):
        nxt = []
        for cur in frontier:
            for nb, e in adj.get(cur, []):
                if e["id"] not in [x["id"] for x in visited_edges]:
                    visited_edges.append(e)
                if nb not in seen:
                    seen.add(nb)
                    nxt.append(nb)
        frontier = nxt
    return {
        "start": doc_id,
        "docs": {i: docs[i] for i in seen if i in docs},
        "nodes": {i: nodes[i] for i in seen if i in nodes},
        "edges": visited_edges,
        "missing": [i for i in seen if i not in docs and i not in nodes],
    }


def graph_view() -> dict[str, Any]:
    """整图投影（前端力导向画布用）。文档量级几百以内，一次全量没问题。"""
    with db.connect() as conn:
        docs = [dict(r) for r in conn.execute(
            "SELECT id, title, summary, keywords, status, updated_at FROM docgraph_docs")]
        nodes = [dict(r) for r in conn.execute("SELECT id, name, kind FROM docgraph_nodes")]
        edges = [dict(r) for r in conn.execute(
            "SELECT id, src, dst, kind, weight, origin FROM docgraph_edges")]
    degree: dict[str, int] = {}
    for e in edges:
        degree[e["src"]] = degree.get(e["src"], 0) + 1
        degree[e["dst"]] = degree.get(e["dst"], 0) + 1
    for d in docs:
        d["degree"] = degree.get(d["id"], 0)
    for n in nodes:
        n["degree"] = degree.get(n["id"], 0)
    return {"docs": docs, "nodes": nodes, "edges": edges,
            "stats": {"docs": len(docs), "nodes": len(nodes), "edges": len(edges)}}


# ── 搜索（向量优先，关键词降级）──────────────────────────────
def search(query: str, limit: int = 10) -> dict[str, Any]:
    q = (query or "").strip()
    if not q:
        return {"error": "query 不能为空"}
    limit = max(1, min(int(limit or 10), 50))
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, title, summary, keywords, status, vector FROM docgraph_docs"
            " WHERE status='ready'")]
    if not rows:
        return {"query": q, "mode": "none", "count": 0, "results": []}
    results: list[dict[str, Any]] = []
    mode = "hybrid"
    try:
        import numpy as np

        qv = np.array(embed_texts([q])[0], dtype=np.float32)
        have = []
        for d in rows:
            if d.get("vector"):
                v = np.frombuffer(d["vector"], dtype="<f4")
                if v.size == len(qv):
                    have.append((d, v))
        if have:
            mats = np.stack([v for _, v in have])
            norms = np.linalg.norm(mats, axis=1)
            norms[norms == 0] = 1
            sims = mats @ qv / (norms * (np.linalg.norm(qv) + 1e-10))
            # A-MEM 同款混合打分（HybridRetriever alpha=0.5）：语义 0.5 +
            # 关键词 0.5（BM25 的近似）。纯向量漏型号/术语这类必须字面命中的
            # 查询，纯关键词漏同义表述，混合互补。
            kws = _keyword_scores(q, [d for d, _ in have])
            cand = []
            for i in np.argsort(sims)[::-1][:limit * 3]:
                vec = float(sims[i])
                if vec < VECTOR_THRESHOLD and kws[i] <= 0:
                    continue
                cand.append((vec, 0.5 * vec + 0.5 * kws[i], have[i][0]))
            cand.sort(key=lambda x: x[1], reverse=True)
            results = [_hit(d, blended, _level(vec)) for vec, blended, d in cand[:limit]]
    except RuntimeError:
        mode = "keyword"  # fastembed 不可用：整体走关键词路径
    if mode == "keyword" or not results:
        kws = _keyword_scores(q, rows)
        order = sorted(range(len(rows)), key=lambda i: kws[i], reverse=True)[:limit]
        results = [
            _hit(rows[i], kws[i], "关键词命中" if kws[i] > 0 else "弱相关")
            for i in order if kws[i] > 0
        ]
        mode = "keyword"
    return {"query": q, "mode": mode, "count": len(results), "results": results[:limit]}


def _hit(d: dict[str, Any], score: float, level: str) -> dict[str, Any]:
    try:
        kws = json.loads(d.get("keywords") or "[]")
    except Exception:
        kws = []
    return {
        "id": d["id"], "title": d["title"],
        "summary": (d.get("summary") or "")[:160],
        "keywords": kws[:6],
        "score": round(float(score), 4), "relevance": level,
    }


def _level(score: float) -> str:
    """裸分数翻译成人话，供 LLM 判断该不该采信（借鉴 WeKnora）。"""
    if score >= 0.75:
        return "高相关"
    if score >= 0.60:
        return "中相关"
    if score >= VECTOR_THRESHOLD:
        return "低相关"
    return "弱相关"


# ── lint（例行巡检，Agent Wiki 的教训：污染要能被发现）──────────
def lint() -> dict[str, Any]:
    issues: list[dict[str, str]] = []
    with db.connect() as conn:
        docs = {r["id"]: dict(r) for r in conn.execute(
            "SELECT id, title, status FROM docgraph_docs")}
        nodes = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM docgraph_nodes")}
        edges = [dict(r) for r in conn.execute("SELECT * FROM docgraph_edges")]
    known = {**{k: "doc" for k in docs}, **{k: "node" for k in nodes}}
    for e in edges:
        for end in (e["src"], e["dst"]):
            if end not in known:
                issues.append({"kind": "dangling_edge", "detail": f"边 {e['id']} 端点 {end} 不存在"})
    orphans = [d["title"] for d in docs.values()
               if not any(e["src"] == d["id"] or e["dst"] == d["id"] for e in edges)]
    if orphans:
        issues.append({"kind": "orphan_docs", "detail": "无边孤岛文档: " + "、".join(orphans[:8])})
    nlist = sorted(nodes.values(), key=lambda x: x["name"])
    for i in range(len(nlist)):
        for j in range(i + 1, len(nlist)):
            ratio = SequenceMatcher(None, nlist[i]["name"], nlist[j]["name"]).ratio()
            if ratio >= DUP_NAME_RATIO:
                issues.append({
                    "kind": "dup_nodes",
                    "detail": f"疑似同义节点「{nlist[i]['name']}」与「{nlist[j]['name']}」（相似度 {ratio:.2f}）",
                })
    failed = [d["title"] for d in docs.values() if d["status"] == "failed"]
    if failed:
        issues.append({"kind": "failed_docs", "detail": "入库失败待重试: " + "、".join(failed[:8])})
    return {"issues": issues, "count": len(issues)}


# ── 待审队列 ─────────────────────────────────────────────────
def list_pending() -> dict[str, Any]:
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM docgraph_pending ORDER BY created_at DESC LIMIT 200")]
    for r in rows:
        try:
            r["data"] = json.loads(r.pop("payload") or "{}")
        except Exception:
            r["data"] = {}
    return {"count": len(rows), "items": rows}


def confirm_pending(pending_id: str) -> dict[str, Any]:
    """批准一条待审：node → 入词表（并把提议来源文档挂 belongs_to）；edge → 直接建。"""
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM docgraph_pending WHERE id=?", (pending_id,)).fetchone()
        if row is None:
            return {"error": f"待审项不存在: {pending_id}"}
        data = json.loads(row["payload"] or "{}")
        if row["kind"] == "node":
            name = (data.get("name") or "").strip()
            if not name:
                return {"error": "待审节点缺 name"}
            exist = conn.execute(
                "SELECT id FROM docgraph_nodes WHERE name=?", (name,)).fetchone()
            if exist:
                nid = exist["id"]
            else:
                nid = "nd-" + uuid.uuid4().hex[:12]
                conn.execute(
                    "INSERT INTO docgraph_nodes (id, name, kind, aliases, system, created_at)"
                    " VALUES (?,?,?,'',0,?)",
                    (nid, name, data.get("kind") or "category", _now()),
                )
            from_doc = data.get("from_doc")
            if from_doc:
                d = conn.execute(
                    "SELECT id FROM docgraph_docs WHERE title=?", (from_doc,)).fetchone()
                if d:
                    _link(conn, d["id"], nid, "belongs_to", 1.0, "user")
        else:
            r = _link(conn, data.get("doc_id") or "", data.get("dst") or "",
                      data.get("kind") or "related_to",
                      data.get("weight") or 1.0, "user")
            if r.get("error"):
                return r
        conn.execute("DELETE FROM docgraph_pending WHERE id=?", (pending_id,))
    return {"status": "ok"}


def reject_pending(pending_id: str) -> dict[str, Any]:
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM docgraph_pending WHERE id=?", (pending_id,))
        if cur.rowcount == 0:
            return {"error": f"待审项不存在: {pending_id}"}
    return {"status": "ok"}


# ── 词表管理（用户/智能体共用的写入口）────────────────────────
def manage_vocab(action: str, name: str = "", new_name: str = "",
                 kind: str = "category", aliases: list[str] | None = None,
                 node_id: str = "") -> dict[str, Any]:
    a = (action or "").strip()
    name = (name or "").strip()
    with db.connect() as conn:
        if a == "add_node":
            if not name:
                return {"error": "name 不能为空"}
            if conn.execute("SELECT 1 FROM docgraph_nodes WHERE name=?", (name,)).fetchone():
                return {"error": f"节点「{name}」已存在"}
            conn.execute(
                "INSERT INTO docgraph_nodes (id, name, kind, aliases, system, created_at)"
                " VALUES (?,?,?,?,0,?)",
                ("nd-" + uuid.uuid4().hex[:12], name,
                 kind if kind in ("category", "project", "person", "topic") else "category",
                 json.dumps([a2.strip() for a2 in (aliases or []) if a2.strip()],
                            ensure_ascii=False),
                 _now()),
            )
            return {"status": "ok"}
        if a == "delete_node":
            target = node_id or _by_name(conn, name)
            if not target:
                return {"error": "节点不存在"}
            row = conn.execute("SELECT system FROM docgraph_nodes WHERE id=?", (target,)).fetchone()
            if row and row["system"]:
                return {"error": "种子节点不能删除（词表骨架）"}
            conn.execute("DELETE FROM docgraph_nodes WHERE id=?", (target,))
            conn.execute("DELETE FROM docgraph_edges WHERE src=? OR dst=?", (target, target))
            return {"status": "ok"}
        if a == "rename_node":
            target = node_id or _by_name(conn, name)
            if not target or not new_name.strip():
                return {"error": "节点或 new_name 缺失"}
            if conn.execute(
                "SELECT 1 FROM docgraph_nodes WHERE name=? AND id<>?",
                (new_name.strip(), target),
            ).fetchone():
                return {"error": f"节点「{new_name}」已存在"}
            conn.execute(
                "UPDATE docgraph_nodes SET name=? WHERE id=?", (new_name.strip(), target))
            return {"status": "ok"}
        if a == "alias_node":
            target = node_id or _by_name(conn, name)
            if not target:
                return {"error": "节点不存在"}
            row = conn.execute("SELECT aliases FROM docgraph_nodes WHERE id=?", (target,)).fetchone()
            try:
                cur = json.loads(row["aliases"] or "[]")
            except Exception:
                cur = []
            merged = sorted(set(cur) | {x.strip() for x in (aliases or []) if x.strip()})
            conn.execute(
                "UPDATE docgraph_nodes SET aliases=? WHERE id=?",
                (json.dumps(merged, ensure_ascii=False), target))
            return {"status": "ok", "aliases": merged}
        return {"error": f"未知 action: {a}"}


def _by_name(conn, name: str) -> str:
    if not name:
        return ""
    row = conn.execute("SELECT id FROM docgraph_nodes WHERE name=?", (name,)).fetchone()
    return row["id"] if row else ""


# ── 系统提示注入 ──────────────────────────────────────────────
_stamp_cache: tuple[int, int, int, str] | None = None
_text_cache = ""


def prompt_section() -> str:
    """图谱库非空才注入。缓存键：文档数+节点数+待审数+最近更新。"""
    global _stamp_cache, _text_cache
    ensure_vocab()
    with db.connect() as conn:
        nd = conn.execute("SELECT COUNT(*) n FROM docgraph_docs").fetchone()["n"]
        nn = conn.execute("SELECT COUNT(*) n FROM docgraph_nodes").fetchone()["n"]
        np_ = conn.execute("SELECT COUNT(*) n FROM docgraph_pending").fetchone()["n"]
        last = conn.execute(
            "SELECT COALESCE(MAX(updated_at),0) m FROM docgraph_docs").fetchone()["m"]
    if nd == 0:
        return ""
    key = (nd, nn, np_, str(last))
    if _stamp_cache == key and _text_cache:
        return _text_cache
    with db.connect() as conn:
        vocab = "、".join(r["name"] for r in conn.execute("SELECT name FROM docgraph_nodes ORDER BY name"))
    text = (
        "## 图谱库\n"
        "本机有一个文档图谱库：文档=节点，分类走受控词表，关系=边（belongs_to / related_to）。"
        "涉及用户的资料文档、找资料、问「哪些文档属于某类」「某文档和什么相关」时优先用它：\n"
        f"1. `dgraph_search(\"关键词\")` 语义检索（向量 + 关键词双路）；\n"
        "2. `dgraph_read(id)` 读文档全文；`dgraph_neighbors(id, depth)` 沿边找关联；\n"
        "3. `dgraph_save(title, text 或 path)` 存入新文档（自动摘要、自动挂分类与相关边，"
        "低置信进待审，不打扰用户）；\n"
        "4. 分类只能从词表选：" + vocab + "。不够用就说明理由让用户确认，不要自造。\n"
        f"当前 {nd} 篇文档、{nn} 个词表节点"
        + (f"、{np_} 条待审" if np_ else "") + "。"
    )
    if len(text) > 1600:
        text = text[:1600] + "…"
    _stamp_cache = key
    _text_cache = text
    return text


# ── 智能体工具（读 3 + 写 2）─────────────────────────────────
from langchain_core.tools import tool  # noqa: E402


@tool
def dgraph_search(query: str, limit: int = 8) -> str:
    """Semantic search over the document graph library (vector + keyword fallback), returns doc ids/titles/summaries/relevance."""
    return json.dumps(search(query, limit), ensure_ascii=False)


@tool
def dgraph_read(doc_id: str) -> str:
    """Read one document from the graph library in full by id (from dgraph_search / dgraph_neighbors)."""
    return json.dumps(get_doc(doc_id, with_text=True), ensure_ascii=False)


@tool
def dgraph_neighbors(doc_id: str, depth: int = 1) -> str:
    """Walk the graph from a document: its categories (belongs_to) and related documents (related_to), up to 3 hops."""
    return json.dumps(neighbors(doc_id, depth), ensure_ascii=False)


@tool
def dgraph_save(title: str, text: str = "", path: str = "") -> str:
    """Save a document into the graph library. Give the full text via `text`, or a local file path via `path` (pdf/txt/md/image; parsing and wiki-ization run in background). Categories are picked from the controlled vocabulary; do not invent new ones."""
    from . import docgraph_ingest  # 延迟导入避免环

    r = begin_doc(title, text, path)
    if r.get("error"):
        return json.dumps(r, ensure_ascii=False)
    if not r.get("dup"):
        docgraph_ingest.spawn(r["id"])
    return json.dumps({
        "status": "ok", "id": r["id"], "dup": r.get("dup", False),
        "detail": "后台解析与织边中，可用 dgraph_search 查看进度结果",
    }, ensure_ascii=False)


@tool
def dgraph_manage(action: str, name: str = "", new_name: str = "",
                  kind: str = "category", aliases: str = "", node_id: str = "",
                  pending_id: str = "", doc_id: str = "") -> str:
    """Write operations on the graph library. Actions:
    add_node(name, kind, aliases=逗号分隔) / rename_node(name, new_name) / alias_node(name, aliases) /
    delete_node(name) / confirm(pending_id) / reject(pending_id) / list_pending() /
    link(doc_id, node_id, kind=belongs_to|related_to) / unlink(doc_id, node_id) / delete_doc(doc_id) / lint().
    Seed vocabulary nodes (智能体/深度学习/组会/文献/仪器) cannot be deleted."""
    a = (action or "").strip()
    alias_list = [x.strip() for x in (aliases or "").split(",") if x.strip()]
    if a in ("add_node", "rename_node", "alias_node", "delete_node"):
        return json.dumps(manage_vocab(
            a, name, new_name, kind, alias_list, node_id), ensure_ascii=False)
    if a == "confirm":
        return json.dumps(confirm_pending(pending_id), ensure_ascii=False)
    if a == "reject":
        return json.dumps(reject_pending(pending_id), ensure_ascii=False)
    if a == "list_pending":
        return json.dumps(list_pending(), ensure_ascii=False)
    if a in ("link", "unlink"):
        with db.connect() as conn:
            if a == "link":
                r = _link(conn, doc_id, node_id, "related_to", 1.0, "user")
            else:
                cur = conn.execute(
                    "DELETE FROM docgraph_edges WHERE ((src=? AND dst=?) OR (dst=? AND src=?))"
                    " AND kind='related_to'",
                    (doc_id, node_id, doc_id, node_id),
                )
                r = {"status": "ok"} if cur.rowcount else {"error": "边不存在"}
        return json.dumps(r, ensure_ascii=False)
    if a == "delete_doc":
        return json.dumps(delete_doc(doc_id), ensure_ascii=False)
    if a == "lint":
        return json.dumps(lint(), ensure_ascii=False)
    return json.dumps({"error": f"未知 action: {a}"}, ensure_ascii=False)


TOOLS = [dgraph_search, dgraph_read, dgraph_neighbors, dgraph_save, dgraph_manage]

SPEC: dict[str, dict[str, str]] = {
    "dgraph_search": {"label": "搜图谱库", "intent": "search", "hint": "语义检索"},
    "dgraph_read": {"label": "读图谱文档", "intent": "read", "hint": "文档 id"},
    "dgraph_neighbors": {"label": "图谱邻域", "intent": "read", "hint": "沿边走"},
    "dgraph_save": {"label": "存入图谱库", "intent": "generic", "hint": "后台织边"},
    "dgraph_manage": {"label": "管理图谱库", "intent": "generic", "hint": "词表/待审"},
}
