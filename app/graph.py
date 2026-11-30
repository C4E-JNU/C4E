"""知识图谱查询：把 TruthCross 的 4.6 万节点 / 10 万边做成智能体能查的东西。

主流怎么做（先说清楚，再解释为什么这么实现）
--------------------------------------------
让智能体查业务数据，主流有两条路：

1. **跑一个数据库 + 官方 MCP server**。图数据库是 Neo4j + `mcp-neo4j-cypher`
   （模型写 Cypher）；关系库是 `mcp-server-sqlite`（列库 → 描述表 → 只读查询三件套）。
   好处是模型用"它已经会的"查询语言；代价是用户得装数据库服务。
2. **把数据落进手边的库，给一组受控工具**。官方 sqlite MCP 就是这条，
   Anthropic 自己的 filesystem/git MCP 也是这个形态：能力窄、边界清楚。

本项目是"单机、零外部服务、一个 SQLite 文件"的定位，所以选 2，
但**保留 1 的能力等价物**：`graph_query` 只放行 SELECT，表结构就是
`nodes / edges` 两张表，模型想"写 Cypher"时写 SQL 即可（它是同一件事的关系代数表达）。

GraphRAG 为什么没做（也写清楚，免得被问住）
----------------------------------------
微软 GraphRAG 的路子是"LLM 预先把社区写成摘要 + embedding 检索"。它适合
**没有明确 schema 的文本堆**（小说、新闻）。这个图谱是**强 schema 的**：
30 种标签、30 种关系、每个节点有业务主键。这种情况下让模型写查询比让它做
向量近邻更准、更便宜、可解释——向量检索没法回答"哪些催化剂同时含 Fe 和 Cu
且在 pH=3 下去除率 > 90%"这种结构性问题。所以：**结构查询优先，不做 embedding**。
（与项目既有的"向量索引明确不做"结论一致：dsh / ZCode 源码里也没有。）

工具设计的三条硬约束
------------------
1. **每一步输出都要有上限**。Catalyst 节点有 118 个属性，直接全返回会吃掉
   几千 token。这里统一截断：单值 220 字符、单次返回 ≤ 4KB。
2. **模型不知道 key 的格式**。业务键长这样：`05_Khovanets(e)::C1`。所以必须
   先 `graph_schema` 看有什么、再 `graph_search` 找 key、再 `graph_node` 看详情。
   schema 工具的返回里直接写了这个流程。
3. **只读打开数据库**（`mode=ro`）。查询工具不该有可能写坏 97MB 的图谱库；
   就算 SQL 白名单漏了一条，SQLite 也会在文件层拒绝写。
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

from langchain_core.tools import tool

from .config import settings

MAX_VALUE = 220        # 单个属性值截断
MAX_ROWS = 40          # 单次返回行数
MAX_TEXT = 6000        # 单次返回总字符（约 2k token，给 113 属性的 Catalyst 也够用）
NODE_BUDGET = 4600     # graph_node 里留给属性正文的预算，剩下的位置用来列"没显示的字段名"
DB_NAME = "truthcross.sqlite"

# 只读查询白名单：只允许单条 SELECT / WITH ... SELECT
_SQL_OK = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)
_SQL_BAD = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|vacuum|reindex|replace|truncate)\b",
    re.IGNORECASE,
)

_init_lock = threading.Lock()


def db_path() -> Path:
    """图谱库位置：`data/graph/truthcross.sqlite`（由 scripts/import_graph.py 生成）。"""
    return Path(settings.data_dir) / "graph" / DB_NAME


def available() -> bool:
    return db_path().exists()


def _connect() -> sqlite3.Connection:
    # mode=ro：文件级只读。白名单是"不让人误写"，这里是"写不进去"
    conn = sqlite3.connect(f"file:{db_path().as_posix()}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _clip(v: Any, n: int = MAX_VALUE) -> Any:
    if isinstance(v, str) and len(v) > n:
        return v[:n] + f"…（共 {len(v)} 字）"
    return v


def _pack(props_json: str, limit: int = MAX_VALUE) -> dict[str, Any]:
    """props JSON → 字典，丢掉空值（图谱里大量 *_raw 为空串，占位没意义）。"""
    try:
        props = json.loads(props_json or "{}")
    except ValueError:
        return {}
    if not isinstance(props, dict):
        return {}
    return {k: _clip(v, limit) for k, v in props.items() if v not in ("", None, [], {})}


def _trim(text: str) -> str:
    if len(text) <= MAX_TEXT:
        return text
    return text[:MAX_TEXT] + f"\n…（结果已截断，共 {len(text)} 字符；请缩小查询范围）"


# ---------------- 查询原语 ----------------

def stats() -> dict[str, Any]:
    with _connect() as conn:
        meta = {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM meta")}
        labels = {r["label"]: r["c"] for r in conn.execute(
            "SELECT label, COUNT(*) c FROM nodes GROUP BY label ORDER BY c DESC")}
        rels = {r["type"]: r["c"] for r in conn.execute(
            "SELECT type, COUNT(*) c FROM edges GROUP BY type ORDER BY c DESC")}
    return {"labels": labels, "rels": rels, "meta": meta}


_stamp: tuple[float, str] | None = None


def prompt_section() -> str:
    """系统提示里的图谱一段。库不存在就返回空——不给模型一个查不了的入口。

    规模信息按库文件的 mtime 缓存：`dynamic_prompt` 每轮都会调这里，
    而两张 GROUP BY 扫 14 万行虽然只要几十毫秒，也没必要每轮都做。
    """
    global _stamp
    if not available():
        return ""
    path = db_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return ""
    key = (mtime, str(path))
    if _stamp and _stamp[0] == mtime and _stamp[1] == str(path):
        cached = getattr(prompt_section, "_text", "")
        if cached:
            return cached
    s = stats()
    n, e = sum(s["labels"].values()), sum(s["rels"].values())
    text = (
        f"## 本地知识图谱（TruthCross）\n"
        f"本机有一份 Fenton / 类 Fenton 催化降解文献的知识图谱：{n} 个节点、{e} 条边，"
        f"{len(s['labels'])} 种节点类型（Paper / Catalyst / Experiment / Curve / Contradiction 等）、"
        f"{len(s['rels'])} 种关系类型。\n"
        "遇到催化剂、污染物、降解条件、动力学、文献证据或矛盾结论这类问题，"
        "**先查图谱再回答**，不要凭记忆编数据：\n"
        "1. `graph_schema` 看有哪些标签、关系与属性（本轮第一次用图谱时先调它）；\n"
        "2. `graph_search` 按名称 / 化学式 / paper_id 找到节点 key；\n"
        "3. `graph_node` 看属性与关联，`graph_neighbors` 沿关系往外走；\n"
        "4. `graph_query` 执行只读 SQL（表：nodes / edges）做聚合与多跳统计。\n"
        "回答里带上关键节点 key 与来源论文，方便核对。"
    )
    _stamp = key
    prompt_section._text = text  # type: ignore[attr-defined]
    return text


def schema_text() -> str:
    """给模型看的"这张图有什么"。第一步必调，否则它只能瞎猜 key。"""
    s = stats()
    labels, rels = s["labels"], s["rels"]
    total_n = sum(labels.values())
    total_e = sum(rels.values())
    lines = [
        f"# TruthCross 图谱（{total_n} 节点 / {total_e} 边）",
        "",
        "## 节点标签（标签: 数量 — 代表属性）",
    ]
    # 每个标签挑 3 个有区分度的属性，让模型知道能按什么筛
    with _connect() as conn:
        for label, cnt in labels.items():
            row = conn.execute(
                "SELECT props FROM nodes WHERE label=? LIMIT 1", (label,)).fetchone()
            keys = []
            if row:
                keys = [k for k, v in _pack(row["props"], 60).items()][:6]
            lines.append(f"- **{label}** ({cnt}) — {', '.join(keys) if keys else '（无属性）'}")
    lines += ["", "## 关系类型（起点 -> 终点 : 数量）"]
    with _connect() as conn:
        for rel, cnt in rels.items():
            row = conn.execute(
                "SELECT src_label, dst_label FROM edges WHERE type=? LIMIT 1", (rel,)).fetchone()
            pair = f"{row['src_label']} -> {row['dst_label']}" if row else ""
            lines.append(f"- **{rel}** ({cnt}) {pair}")
    lines += [
        "",
        "## 怎么查",
        "1. `graph_search` 用中文/英文关键词找节点，拿到 key（形如 `05_Khovanets(e)::C1`）；",
        "2. `graph_node` 看某个 key 的全部属性与直接关联；",
        "3. `graph_neighbors` 沿某个关系类型往外走（可指定方向）；",
        "4. `graph_query` 写只读 SQL（只有 nodes / edges 两张表），做聚合与多跳。",
        "不要凭想象编 key——每次先搜。",
        "",
        "## 表结构（graph_query 用）",
        "nodes(id, label, key, name, props)——props 是 JSON 字符串；",
        "edges(id, type, src_label, src_key, dst_label, dst_key, props)。",
    ]
    return _trim("\n".join(lines))


def search_nodes(query: str, label: str | None = None, limit: int = 15) -> str:
    q = (query or "").strip()
    if not q:
        return "查询词不能为空。"
    limit = max(1, min(MAX_ROWS, limit))
    like = f"%{q}%"
    # 同时匹配 name 与 key：模型经常拿 paper_id（如 "05_Khovanets(e)"）来定位，
    # 而 paper_id 只存在 key 里、不在 name（name 是论文标题）里。
    where = "(name LIKE ? OR key LIKE ?)" + (" AND label = ?" if label else "")
    wh_args: list[Any] = [like, like] + ([label] if label else [])
    # 按 (label, name) 聚合：图谱里"Fe3O4"这一个名字对应 907 个 Catalyst 节点，
    # 逐个列出来对模型是纯噪声——它需要知道"同名有一堆，怎么再细分"，
    # 而不是看 907 行一样的字符串。代表 key 取 MIN(key)，数量单独标出来。
    sql = f"""
        SELECT label, name, MIN(key) AS key, COUNT(*) AS n
        FROM nodes WHERE {where}
        GROUP BY label, name
        ORDER BY (name = ?) DESC, (name LIKE ?) DESC, LENGTH(name), n DESC
        LIMIT ?"""
    args = wh_args + [q, f"{q}%", limit]
    with _connect() as conn:
        rows = conn.execute(sql, args).fetchall()
        total = conn.execute(f"SELECT COUNT(*) c FROM nodes WHERE {where}", wh_args).fetchone()["c"]
        by_label = conn.execute(
            f"SELECT label, COUNT(*) c FROM nodes WHERE {where} GROUP BY label ORDER BY c DESC",
            wh_args).fetchall()
    if not rows:
        hint = f"（限定了 label={label}）" if label else "；可以换英文/化学式，或先 `graph_schema` 看有哪些标签"
        return f"没有匹配「{q}」的节点{hint}。"
    out = [f"「{q}」命中 {total} 个节点：" +
           ", ".join(f"{r['label']} {r['c']}" for r in by_label)]
    if total > len(rows):
        out.append("（同名的已合并成一行，括号里是节点数）")
    for r in rows:
        suffix = f"  ×{r['n']} 个同名节点" if r["n"] > 1 else ""
        out.append(f"- [{r['label']}] {r['name']}{suffix}  `{r['key']}`")
    return _trim("\n".join(out))


def node_detail(key: str, label: str | None = None) -> str:
    key = (key or "").strip()
    if not key:
        return "key 不能为空。"
    with _connect() as conn:
        if label:
            row = conn.execute(
                "SELECT * FROM nodes WHERE key=? AND label=? LIMIT 1", (key, label)).fetchone()
        else:
            row = conn.execute("SELECT * FROM nodes WHERE key=? LIMIT 1", (key,)).fetchone()
        if not row:
            return f"没有 key=`{key}` 的节点。先用 graph_search 搜名字拿到准确的 key。"
        props = _pack(row["props"])
        # Catalyst 有 113 个属性（73 个非空），全塞进来要 5KB 以上。
        # 做法：按预算填正文，超出部分只列**字段名**（不列值），
        # 模型由此知道"还有什么"，需要具体值时用 graph_query + json_extract 精确取。
        head = [
            f"# {row['label']} · {row['name']}",
            f"key: `{row['key']}`",
            "",
            "## 属性",
        ]
        used = sum(len(x) + 1 for x in head)
        shown: list[str] = []
        hidden: list[str] = []
        for k, v in props.items():
            line = f"- {k}: {v}"
            if used + len(line) + 1 <= NODE_BUDGET:
                shown.append(line)
                used += len(line) + 1
            else:
                hidden.append(k)
        out = head + shown
        if hidden:
            out.append(
                f"\n（另有 {len(hidden)} 个属性未展开：{', '.join(hidden)}；"
                f"要取值用 graph_query，如 SELECT json_extract(props,'$.{hidden[0]}') FROM nodes WHERE key='{row['key']}'）"
            )
        # 关联按关系类型聚合：一个 Experiment 有几十条边，全列出来没意义
        rels = conn.execute(
            """SELECT type, src_key, dst_key,
                      CASE WHEN src_key = ? THEN 'out' ELSE 'in' END AS dir, COUNT(*) OVER (
                        PARTITION BY type, CASE WHEN src_key = ? THEN 'out' ELSE 'in' END) AS n
               FROM edges WHERE src_key = ? OR dst_key = ?
               ORDER BY type""",
            (key, key, key, key),
        ).fetchall()
    if not rels:
        out.append("\n（没有关联边：这是一个孤立节点）")
        return _trim("\n".join(out))

    grouped: dict[str, list[str]] = {}
    for r in rels:
        other = r["dst_key"] if r["dir"] == "out" else r["src_key"]
        bucket = f"{r['type']}({r['dir']})"
        grouped.setdefault(bucket, [])
        if len(grouped[bucket]) < 6:
            grouped[bucket].append(other)
    out.append("\n## 关联（每组最多列 6 个；要看全用 graph_neighbors）")
    for k, items in grouped.items():
        total = next(r["n"] for r in rels if f"{r['type']}({r['dir']})" == k)
        out.append(f"- {k} ×{total}: " + ", ".join(f"`{i}`" for i in items))
    return _trim("\n".join(out))


def neighbors(key: str, rel: str | None = None, direction: str = "both",
              limit: int = 20) -> str:
    key = (key or "").strip()
    if not key:
        return "key 不能为空。"
    limit = max(1, min(MAX_ROWS, limit))
    direction = (direction or "both").lower()
    where, args = [], []
    if direction in ("out", "both"):
        where.append("src_key = ?")
        args.append(key)
    if direction in ("in", "both"):
        where.append("dst_key = ?")
        args.append(key)
    sql = f"""SELECT e.type, e.src_label, e.src_key, e.dst_label, e.dst_key,
                     CASE WHEN e.src_key = ? THEN 'out' ELSE 'in' END AS dir
              FROM edges e WHERE ({' OR '.join(where)})"""
    params: list[Any] = [key] + args
    if rel:
        sql += " AND e.type = ?"
        params.append(rel)
    sql += " LIMIT ?"
    params.append(limit)
    with _connect() as conn:
        rows = conn.execute(sql, params).fetchall()
        if not rows:
            return f"`{key}` 没有{'符合该关系的' if rel else ''}邻居。"
        # 把对端名字查出来：只给 key 的话模型还得再查一轮
        out = [f"# `{key}` 的邻居" + (f"（关系 {rel}）" if rel else "")]
        for r in rows:
            other_key = r["dst_key"] if r["dir"] == "out" else r["src_key"]
            other_label = r["dst_label"] if r["dir"] == "out" else r["src_label"]
            name = conn.execute(
                "SELECT name FROM nodes WHERE key=? LIMIT 1", (other_key,)).fetchone()
            arrow = "→" if r["dir"] == "out" else "←"
            out.append(f"- {arrow} {r['type']} [{other_label}] {name['name'] if name else ''} `{other_key}`")
    return _trim("\n".join(out))


def read_query(sql: str, limit: int = 30) -> str:
    s = (sql or "").strip().rstrip(";").strip()
    if not s:
        return "SQL 不能为空。"
    if not _SQL_OK.match(s):
        return "只允许 SELECT / WITH 查询（这是只读图谱库，不能改数据）。"
    if _SQL_BAD.search(s):
        return "语句里出现了写操作关键字。这里只允许只读查询。"
    if ";" in s:
        return "一次只能执行一条语句。"
    limit = max(1, min(MAX_ROWS, limit))
    try:
        with _connect() as conn:
            cur = conn.execute(s)
            rows = cur.fetchmany(limit)
            cols = [d[0] for d in (cur.description or [])]
    except sqlite3.Error as exc:
        return f"SQL 执行失败：{exc}\n可用的表：nodes(id,label,key,name,props) / edges(id,type,src_label,src_key,dst_label,dst_key,props)"
    if not rows:
        return "查询没有返回任何行。"
    out = [" | ".join(cols), "-" * 40]
    for r in rows:
        out.append(" | ".join(str(_clip(r[c], 90)) for c in cols))
    out.append(f"\n（最多返回 {limit} 行；需要更多请加 WHERE 收窄或用聚合）")
    return _trim("\n".join(out))


# ---------------- 工具 ----------------

@tool
def graph_schema() -> str:
    """查看知识图谱的规模、节点标签、关系类型与查询方法。查图谱前先调这个。"""
    if not available():
        return "图谱库还没导入。请先运行 `python scripts/import_graph.py`。"
    return schema_text()


@tool
def graph_search(query: str, label: str = "", limit: int = 15) -> str:
    """按关键词搜索图谱节点，返回节点 key。支持中文、英文、化学式。

    Args:
        query: 关键词，例如 "Fe3O4"、"四环素"、"Khovanets"、"perovskite"
        label: 限定节点类型（如 Catalyst / Paper / Experiment），留空表示全部
        limit: 最多返回多少个，默认 15
    """
    if not available():
        return "图谱库还没导入。请先运行 `python scripts/import_graph.py`。"
    return search_nodes(query, label or None, limit)


@tool
def graph_node(key: str, label: str = "") -> str:
    """按 key 查看一个图谱节点的全部属性与直接关联。key 从 graph_search 得到。

    Args:
        key: 节点业务主键，例如 "05_Khovanets(e)::C1"
        label: 节点类型；同一个 key 理论上唯一，留空即可
    """
    if not available():
        return "图谱库还没导入。请先运行 `python scripts/import_graph.py`。"
    return node_detail(key, label or None)


@tool
def graph_neighbors(key: str, rel: str = "", direction: str = "both", limit: int = 20) -> str:
    """沿某种关系查看相邻节点（比 graph_node 的关联更详细，可指定方向）。

    Args:
        key: 起点节点的 key
        rel: 关系类型，如 HAS_CATALYST / TARGETS / HAS_VARIABLE；留空表示所有关系
        direction: out（出边）/ in（入边）/ both（默认）
        limit: 最多返回多少条，默认 20
    """
    if not available():
        return "图谱库还没导入。请先运行 `python scripts/import_graph.py`。"
    return neighbors(key, rel or None, direction, limit)


@tool
def graph_query(sql: str, limit: int = 30) -> str:
    """对图谱执行只读 SQL（只有 nodes 与 edges 两张表），用于聚合与多跳统计。

    Args:
        sql: 单条 SELECT 语句。nodes(id,label,key,name,props)、edges(id,type,src_label,src_key,dst_label,dst_key,props)
        limit: 最多返回多少行，默认 30
    """
    if not available():
        return "图谱库还没导入。请先运行 `python scripts/import_graph.py`。"
    return read_query(sql, limit)


TOOLS = [graph_schema, graph_search, graph_node, graph_neighbors, graph_query]

# 渲染意图：图谱查询天然是"检索结果"，复用 search 卡片（列表 + 来源），不新造轮子
SPEC: dict[str, dict[str, str]] = {
    "graph_schema": {"label": "图谱结构", "intent": "search", "hint": "标签与关系"},
    "graph_search": {"label": "搜图谱", "intent": "search", "hint": "关键词与节点类型"},
    "graph_node": {"label": "图谱节点", "intent": "read", "hint": "节点 key"},
    "graph_neighbors": {"label": "图谱邻居", "intent": "search", "hint": "节点与关系"},
    "graph_query": {"label": "图谱查询", "intent": "search", "hint": "只读 SQL"},
}
