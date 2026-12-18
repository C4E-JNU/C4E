"""Local, offline knowledge-graph queries for TruthCross.

Why this module
---------------
The application already ships ``graph_query`` backed by a remote Neo4j instance.
That path needs a reachable server and uses Cypher plus bge vector indexes. This
module adds a *second*, fully offline path over the same curated TruthCross graph:
a compressed SQLite database bundled with the application, exposed as a small set
of controlled, read-only query primitives.

Design constraints
------------------
1. Self-contained: the graph is decompressed from ``backend/bundled/truthcross.sqlite.gz``
   into ``workspace/graph/truthcross.sqlite`` on first use. No external service,
   no credentials, no network.
2. Read-only: the SQLite file is opened with ``mode=ro``. ``read_query`` additionally
   whitelists a single SELECT / WITH statement.
3. Bounded output: property values are clipped at 220 chars, each response at 6000
   chars, so one node (some carry 118 properties) cannot flood the context window.
4. Discoverable: ``schema_text`` documents the two-table schema and the exact
   search -> node -> neighbors -> sql workflow, so the model never has to guess keys.

Public helpers are thin sync functions; the agent tool wrappers live in
``agent/tools.py`` (single ``graph_local`` entry with an ``action`` argument).
"""
from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import sqlite3
import threading
from pathlib import Path
from typing import Any

# backend/tools/local_graph.py -> parents[2] is the repository root (same as agent.py).
PROJECT_ROOT = Path(__file__).resolve().parents[2]

DB_NAME = "truthcross.sqlite"
BUNDLED_DB_GZ = PROJECT_ROOT / "backend" / "bundled" / "truthcross.sqlite.gz"

MAX_VALUE = 220
MAX_ROWS = 40
MAX_TEXT = 6000
NODE_BUDGET = 4600

_SQL_OK = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)
# Note: write-op rejection is intentionally NOT a full-text regex scan. A scan would
# falsely reject legitimate SELECTs whose string literals/identifiers contain words
# like 'create' or 'update' (e.g. WHERE name LIKE '%create%'). Safety comes from the
# read-only connection (mode=ro) plus the leading-statement whitelist and single-
# statement check in read_query(). A WITH ... INSERT is still a write and is rejected
# by SQLite itself on the ro connection.

_init_lock = threading.Lock()
_stats_cache: dict[str, Any] = {}
_stats_lock = threading.Lock()

# An extracted DB is reused only if it still carries every table the query tool
# relies on. Older bundles predated the FTS index; without this check they would
# keep being reused after an upgrade and property search would silently degrade
# to name/key-only matching. Keyed by path+mtime, so it is free on the hot path.
_db_validated_key: str | None = None
_DB_REQUIRED_TABLES = ("nodes", "edges", "meta", "node_fts")


def _db_is_current(path: Path) -> bool:
    """True if the extracted DB is readable and has all required tables."""
    global _db_validated_key
    key = f"{path}:{path.stat().st_mtime_ns}"
    if _db_validated_key == key:
        return True
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=1)
        try:
            names = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return False
    ok = all(t in names for t in _DB_REQUIRED_TABLES)
    if ok:
        _db_validated_key = key
    return ok


def db_path() -> Path:
    """Runtime location of the graph database: ``workspace/graph/truthcross.sqlite``."""
    return PROJECT_ROOT / "workspace" / "graph" / DB_NAME


def ensure_graph() -> bool:
    """Materialize the bundled graph on first use. Returns True if the DB is available.

    An extracted DB from an older bundle (e.g. one without the FTS index) or a
    corrupt/partial file is replaced from the shipped bundle, so upgrades do not
    silently lose query capabilities.
    """
    global _db_validated_key
    path = db_path()
    if path.exists() and _db_is_current(path):
        return True
    if not BUNDLED_DB_GZ.exists():
        return False
    with _init_lock:
        if path.exists():
            if _db_is_current(path):
                return True
            try:
                path.unlink()
            except OSError:
                pass  # Windows may hold the file; os.replace below can still win
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".sqlite.extracting")
        with gzip.open(BUNDLED_DB_GZ, "rb") as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
        os.replace(tmp, path)
        _db_validated_key = None
    return True


def available() -> bool:
    return ensure_graph()


def _connect() -> sqlite3.Connection:
    if not ensure_graph():
        raise FileNotFoundError(
            f"Graph database not found at {db_path()} and no bundled copy at {BUNDLED_DB_GZ}"
        )
    conn = sqlite3.connect(f"file:{db_path().as_posix()}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _clip(v: Any, n: int = MAX_VALUE) -> Any:
    if isinstance(v, str) and len(v) > n:
        return v[:n] + f"… (total {len(v)} chars)"
    return v


def _pack(props_json: str, limit: int = MAX_VALUE) -> dict[str, Any]:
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
    return text[:MAX_TEXT] + f"\n… (output truncated at {len(text)} chars; narrow the query)"


# A datum is "flagged" only when a graded contradiction of severity A-D touches
# it. Pending/E contradictions are surfaced as "review" so the model still knows
# the number is contested, without drowning every answer in warnings.
def _flag_level(sev: str, status: str) -> str:
    s = (sev or "").strip().upper()
    st = (status or "").strip().lower()
    if st.startswith("graded") and s in ("A", "B", "C", "D"):
        return "FLAGGED"
    return "REVIEW"


def _unpack_refs(props_json: str) -> list[dict[str, Any]]:
    try:
        v = json.loads(props_json or "{}").get("contradiction_refs")
        return v if isinstance(v, list) else []
    except ValueError:
        return []


def _caution_block(refs: list[dict[str, Any]]) -> list[str]:
    """Render the prominent caution block prepended to a data node's detail."""
    flagged = [r for r in refs if _flag_level(r.get("sev", ""), r.get("status", "")) == "FLAGGED"]
    review = [r for r in refs if r not in flagged]
    out = [f"## ⚠ DATA CAUTION — {len(refs)} contradictions touch this datum "
           f"({len(flagged)} flagged, {len(review)} review)"]
    for r in (flagged + review)[:8]:
        lvl = _flag_level(r.get("sev", ""), r.get("status", ""))
        adopted = (r.get("adopted") or "—")[:70]
        out.append(f"- [{lvl}] {r.get('sev','')}/{r.get('status','')} · `{r.get('cid','')}` · "
                   f"ledger row {r.get('row','?')} · loc={r.get('loc','')[:50]} · "
                   f"adopted={adopted}")
    if len(refs) > 8:
        out.append(f"  … and {len(refs)-8} more. Use action=contradictions key=<this key> for the full list.")
    out.append("→ When citing this value, disclose the contested status and the adopted value "
               "(see ledger_xlsx / ledger_row), or state that the verdict is pending.")
    return out


# ---------------- query primitives ----------------

def stats() -> dict[str, Any]:
    """Label/relationship counts. Cached by DB identity+mtime (called on every prompt build)."""
    path = db_path()
    key = f"{path}:{path.stat().st_mtime_ns}" if path.exists() else "none"
    with _stats_lock:
        hit = _stats_cache.get(key)
        if hit is not None:
            return hit
        with _connect() as conn:
            meta = {r["k"]: r["v"] for r in conn.execute("SELECT k, v FROM meta")}
            labels = {r["label"]: r["c"] for r in conn.execute(
                "SELECT label, COUNT(*) c FROM nodes GROUP BY label ORDER BY c DESC")}
            rels = {r["type"]: r["c"] for r in conn.execute(
                "SELECT type, COUNT(*) c FROM edges GROUP BY type ORDER BY c DESC")}
        result = {"labels": labels, "rels": rels, "meta": meta}
        _stats_cache.clear()
        _stats_cache[key] = result
        return result


def schema_text() -> str:
    s = stats()
    labels, rels = s["labels"], s["rels"]
    total_n, total_e = sum(labels.values()), sum(rels.values())
    lines = [
        f"# TruthCross local graph ({total_n} nodes / {total_e} edges)",
        "",
        "## Node labels (label: count - representative properties)",
    ]
    with _connect() as conn:
        for label, cnt in labels.items():
            row = conn.execute("SELECT props FROM nodes WHERE label=? LIMIT 1", (label,)).fetchone()
            keys = [k for k, _v in _pack(row["props"], 60).items()][:6] if row else []
            lines.append(f"- **{label}** ({cnt}) - {', '.join(keys) if keys else '(no properties)'}")
    lines += ["", "## Relationship types (source -> target : count)"]
    with _connect() as conn:
        for rel, cnt in rels.items():
            row = conn.execute(
                "SELECT src_label, dst_label FROM edges WHERE type=? LIMIT 1", (rel,)).fetchone()
            pair = f"{row['src_label']} -> {row['dst_label']}" if row else ""
            lines.append(f"- **{rel}** ({cnt}) {pair}")
    lines += [
        "",
        "## How to query (graph_local, action=...)",
        "1. action=search - find a node key by keyword/formula/author/journal/DOI/quote;",
        "   search covers names, keys AND tracked properties (authors, doi, journal,",
        "   text_quote, conflicting_value, location, metric_raw, fixed_conditions, ...);",
        "2. action=node - inspect all properties and direct relationships of a key;",
        "3. action=neighbors - traverse one relationship type;",
        "4. action=contradictions - list all contradictions attached to a paper_id, a data key",
        "   (VariableExperiment/Curve), or a contradiction key; each shows severity, verdict,",
        "   adopted value and ledger row. Use this whenever a cited number is flagged as contested;",
        "5. action=sql - read-only SQL on nodes / edges for aggregation and multi-hop queries.",
        "CONTESTED DATA: VariableExperiment/Curve nodes may carry `contradiction_refs`. action=node",
        "auto-prepends a DATA CAUTION block for them; graded A-D = FLAGGED, pending/E = REVIEW.",
        "Never invent keys: always search first.",
        "",
        "## Table schema (for action=sql)",
        "nodes(id, label, key, name, props) - props is a JSON string;",
        "edges(id, type, src_label, src_key, dst_label, dst_key, props).",
    ]
    return _trim("\n".join(lines))


def _fts_available(conn: sqlite3.Connection) -> bool:
    try:
        conn.execute("SELECT 1 FROM node_fts LIMIT 1").fetchone()
        return True
    except sqlite3.Error:
        return False


def _fts_match(q: str) -> str:
    """Quote a user query for FTS5 MATCH (trigram). Doubles inner quotes."""
    return '"' + q.replace('"', '""') + '"'


def search_nodes(query: str, label: str | None = None, limit: int = 15) -> str:
    q = (query or "").strip()
    if not q:
        return "Query must not be empty."
    limit = max(1, min(MAX_ROWS, limit))
    with _connect() as conn:
        use_fts = len(q) >= 3 and _fts_available(conn)  # trigram needs >=3 chars
        if use_fts:
            match = _fts_match(q)
            # FTS returns rowids; join back to nodes for label/name/key and counts.
            where = "node_fts MATCH ?" + (" AND n.label = ?" if label else "")
            args: list[Any] = [match] + ([label] if label else [])
            rows = conn.execute(f"""
                SELECT n.label, n.name, n.key
                FROM node_fts JOIN nodes n ON n.id = node_fts.rowid
                WHERE {where}
                ORDER BY (n.name = ?) DESC, (n.name LIKE ?) DESC, LENGTH(n.name), n.key
                LIMIT ?""", args + [q, f"{q}%", limit]).fetchall()
            total = conn.execute(f"""
                SELECT COUNT(*) c FROM node_fts JOIN nodes n ON n.id = node_fts.rowid
                WHERE {where}""", args).fetchone()["c"]
            by_label = conn.execute(f"""
                SELECT n.label, COUNT(*) c FROM node_fts JOIN nodes n ON n.id = node_fts.rowid
                WHERE {where} GROUP BY n.label ORDER BY c DESC""", args).fetchall()
        else:
            like = f"%{q}%"
            wh = "(name LIKE ? OR key LIKE ?)" + (" AND label = ?" if label else "")
            wa = [like, like] + ([label] if label else [])
            rows = conn.execute(f"""
                SELECT label, name, key FROM nodes WHERE {wh}
                ORDER BY (name = ?) DESC, (name LIKE ?) DESC, LENGTH(name), key
                LIMIT ?""", wa + [q, f"{q}%", limit]).fetchall()
            total = conn.execute(f"SELECT COUNT(*) c FROM nodes WHERE {wh}", wa).fetchone()["c"]
            by_label = conn.execute(
                f"SELECT label, COUNT(*) c FROM nodes WHERE {wh} GROUP BY label ORDER BY c DESC",
                wa).fetchall()
        # Caution flags only for the few returned rows (not all FTS matches) —
        # computing json_extract inside the ranked query made long queries take
        # minutes. A bounded IN lookup on <=limit keys is negligible.
        keys = [r["key"] for r in rows]
        caut_by_key: dict[str, int] = {}
        if keys:
            ph = ",".join("?" for _ in keys)
            for cr in conn.execute(
                f"SELECT key, json_array_length(json_extract(props,'$.contradiction_refs')) c "
                f"FROM nodes WHERE key IN ({ph})", keys):
                if cr["c"] and cr["c"] > 0:
                    caut_by_key[cr["key"]] = cr["c"]
    if not rows:
        hint = f" (label restricted to {label})" if label else "; try a different keyword or call action=schema first"
        return f"No nodes matched '{q}' in names/keys/tracked properties.{hint}"
    out = [f"'{q}' matched {total} nodes: " + ", ".join(f"{r['label']} {r['c']}" for r in by_label)]
    if total > len(rows):
        out.append("(showing closest 1 node per distinct label/key; use action=sql for the full list)")
    for r in rows:
        c = caut_by_key.get(r["key"], 0)
        caut = f"  ⚠{c}" if c > 0 else ""
        out.append(f"- [{r['label']}] {r['name']}  `{r['key']}`{caut}")
    if any("⚠" in x for x in out):
        out.append("(⚠N = node has N contradiction flags; inspect with action=node / action=contradictions)")
    return _trim("\n".join(out))


def node_detail(key: str, label: str | None = None) -> str:
    key = (key or "").strip()
    if not key:
        return "Key must not be empty."
    with _connect() as conn:
        if label:
            row = conn.execute("SELECT * FROM nodes WHERE key=? AND label=? LIMIT 1", (key, label)).fetchone()
        else:
            row = conn.execute("SELECT * FROM nodes WHERE key=? LIMIT 1", (key,)).fetchone()
        if not row:
            return f"No node with key '{key}'. Use graph_local(action=search) to find the exact key first."
        props = _pack(row["props"])
        head = [f"# {row['label']} - {row['name']}", f"key: `{row['key']}`"]
        # Contested data: put the caution ABOVE properties so it cannot be missed.
        refs = _unpack_refs(row["props"])
        if refs:
            head += [""] + _caution_block(refs)
            props.pop("contradiction_refs", None)  # already rendered; avoid duplicate noise
        head += ["", "## Properties"]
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
                f"\n({len(hidden)} more properties not expanded: {', '.join(hidden)}; "
                f"fetch a value with action=sql, e.g. SELECT json_extract(props,'$.{hidden[0]}') "
                f"FROM nodes WHERE key='{row['key']}')"
            )
        rels = conn.execute(
            """SELECT type, src_key, dst_key,
                      CASE WHEN src_key = ? THEN 'out' ELSE 'in' END AS dir, COUNT(*) OVER (
                        PARTITION BY type, CASE WHEN src_key = ? THEN 'out' ELSE 'in' END) AS n
               FROM edges WHERE src_key = ? OR dst_key = ?
               ORDER BY type""",
            (key, key, key, key),
        ).fetchall()
    if not rels:
        out.append("\n(No relationships: this is an isolated node)")
        return _trim("\n".join(out))
    grouped: dict[str, list[str]] = {}
    for r in rels:
        other = r["dst_key"] if r["dir"] == "out" else r["src_key"]
        bucket = f"{r['type']}({r['dir']})"
        grouped.setdefault(bucket, [])
        if len(grouped[bucket]) < 6:
            grouped[bucket].append(other)
    out.append("\n## Relationships (up to 6 per group; use action=neighbors for all)")
    for k, items in grouped.items():
        total = next(r["n"] for r in rels if f"{r['type']}({r['dir']})" == k)
        out.append(f"- {k} x{total}: " + ", ".join(f"`{i}`" for i in items))
    return _trim("\n".join(out))


def contradictions(key: str, limit: int = 20) -> str:
    """List contradictions for a paper_id, a data key (Curve/VE), or a contradiction key.

    Resolves the input in this order: exact Contradiction node -> exact
    VariableExperiment/Curve node (via its contradiction_refs) -> exact Paper
    node or bare paper_id (via HAS_CONTRADICTION edges). Returns severity,
    review status, adopted value and ledger row for each contradiction.
    """
    key = (key or "").strip()
    if not key:
        return "Key must not be empty. Provide a paper_id, a data key, or a contradiction key."
    limit = max(1, min(MAX_ROWS, limit))
    with _connect() as conn:
        node = conn.execute("SELECT label, props FROM nodes WHERE key=? LIMIT 1", (key,)).fetchone()
        rows: list[dict[str, Any]] = []
        title = ""
        if node and node["label"] == "Contradiction":
            p = json.loads(node["props"] or "{}")
            rows = [p]
            title = f"Contradiction `{key}`"
            affected = p.get("affected_keys") or []
        elif node and node["label"] in ("VariableExperiment", "Curve"):
            refs = _unpack_refs(node["props"])
            title = f"{len(refs)} contradictions touching data `{key}`"
            affected = []
            for r in refs:
                full = conn.execute(
                    "SELECT props FROM nodes WHERE label='Contradiction' AND key=? LIMIT 1",
                    (r.get("cid", ""),)).fetchone()
                rows.append(json.loads(full["props"]) if full else r)
        else:
            # Paper node or bare paper_id -> HAS_CONTRADICTION edges
            pid = key
            if node and node["label"] == "Paper":
                pid = key
            recs = conn.execute(
                """SELECT n.props FROM edges e JOIN nodes n ON n.key=e.dst_key
                   WHERE e.type='HAS_CONTRADICTION' AND e.src_key=? LIMIT ?""",
                (pid, limit)).fetchall()
            rows = [json.loads(r["props"]) for r in recs]
            title = f"{len(rows)} contradictions in paper `{pid}`"
            affected = []
    if not rows:
        return (f"No contradictions found for '{key}'. It may be clean, or the key is unknown — "
                "use action=search to confirm the exact key/paper_id.")
    out = [f"# {title}"]
    for p in rows[:limit]:
        lvl = _flag_level(p.get("severity", ""), p.get("review_status", ""))
        adopted = str(p.get("adopted_value") or "—")[:90]
        loc = str(p.get("location") or "")[:60]
        out.append(
            f"- [{lvl}] {p.get('severity','')}/{p.get('review_status','')} "
            f"`{p.get('contradiction_id','')}` · {p.get('evidence_source','')} · "
            f"loc={loc} · ledger row={p.get('ledger_row','?')}\n"
            f"    adopted: {adopted}"
        )
        if p.get("reason"):
            out.append(f"    reason: {str(p['reason'])[:110]}")
    if affected:
        out.append(f"\nAffected data keys ({len(affected)}): " + ", ".join(f"`{k}`" for k in affected[:10]))
    out.append("\nDisclose contested status + adopted value (ledger_xlsx/ledger_row) when citing these data.")
    return _trim("\n".join(out))


def neighbors(key: str, rel: str | None = None, direction: str = "both", limit: int = 20) -> str:
    key = (key or "").strip()
    if not key:
        return "Key must not be empty."
    limit = max(1, min(MAX_ROWS, limit))
    direction = (direction or "both").lower()
    if direction not in ("in", "out", "both"):
        direction = "both"  # tolerate stray model output instead of emitting invalid SQL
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
            qualifier = f" with relationship {rel}" if rel else ""
            return f"'{key}' has no neighbors{qualifier}."
        out = [f"# Neighbors of '{key}'" + (f" (relationship {rel})" if rel else "")]
        for r in rows:
            other_key = r["dst_key"] if r["dir"] == "out" else r["src_key"]
            other_label = r["dst_label"] if r["dir"] == "out" else r["src_label"]
            name = conn.execute("SELECT name FROM nodes WHERE key=? LIMIT 1", (other_key,)).fetchone()
            arrow = "->" if r["dir"] == "out" else "<-"
            out.append(f"- {arrow} {r['type']} [{other_label}] "
                       f"{name['name'] if name else ''} `{other_key}`")
    return _trim("\n".join(out))


def _has_statement_separator(sql: str) -> bool:
    """Detect a semicolon that is actually a statement break, not one inside a literal/comment."""
    i, n = 0, len(sql)
    in_str = False
    while i < n:
        c = sql[i]
        if in_str:
            if c == "'":
                if i + 1 < n and sql[i + 1] == "'":  # SQL escaped quote
                    i += 2
                    continue
                in_str = False
        elif c == "'":
            in_str = True
        elif c == "-" and i + 1 < n and sql[i + 1] == "-":
            j = sql.find("\n", i + 2)
            if j == -1:
                break
            i = j
        elif c == "/" and i + 1 < n and sql[i + 1] == "*":
            j = sql.find("*/", i + 2)
            if j == -1:
                break
            i = j + 1
        elif c == ";":
            return True
        i += 1
    return False


def read_query(sql: str, limit: int = 30) -> str:
    s = (sql or "").strip().rstrip(";").strip()
    if not s:
        return "SQL must not be empty."
    if not _SQL_OK.match(s):
        return "Only SELECT / WITH queries are allowed (this graph database is read-only)."
    if _has_statement_separator(s):
        return "Only one statement at a time is allowed."
    limit = max(1, min(MAX_ROWS, limit))
    try:
        with _connect() as conn:
            cur = conn.execute(s)
            rows = cur.fetchmany(limit)
            cols = [d[0] for d in (cur.description or [])]
    except sqlite3.Error as exc:
        return (f"SQL failed: {exc}\nAvailable tables: "
                "nodes(id,label,key,name,props) / edges(id,type,src_label,src_key,dst_label,dst_key,props)")
    if not rows:
        return "The query returned no rows."
    out = [" | ".join(cols), "-" * 40]
    for r in rows:
        out.append(" | ".join(str(_clip(r[c], 90)) for c in cols))
    out.append(f"\n(At most {limit} rows returned; add a WHERE clause or use aggregation for more.)")
    return _trim("\n".join(out))


def prompt_section() -> str:
    """Short graph section appended to the system prompt when the tool is enabled."""
    if not available():
        return ""
    s = stats()
    n, e = sum(s["labels"].values()), sum(s["rels"].values())
    return (
        "## Offline knowledge graph (graph_local)\n"
        f"A bundled, offline copy of the TruthCross catalysis-degradation graph is available: "
        f"{n} nodes / {e} edges across {len(s['labels'])} node labels and {len(s['rels'])} "
        "relationship types. It needs no network or Neo4j connection.\n"
        "For questions about catalysts, pollutants, degradation conditions, kinetics, paper "
        "evidence or contradictory findings, query it before answering instead of inventing "
        "numbers from memory:\n"
        "1. graph_local(action=schema) - inspect labels, relationships and query workflow (call first);\n"
        "2. graph_local(action=search, query=...) - find node keys by name/formula/paper_id,\n"
        "   or by author, journal, DOI, quoted evidence and experimental conditions;\n"
        "3. graph_local(action=node|neighbors, key=...) - inspect properties and traverse edges;\n"
        "4. graph_local(action=contradictions, key=...) - list all contradictions for a paper_id,\n"
        "   a data key or a contradiction key (severity / verdict / adopted value / ledger row);\n"
        "5. graph_local(action=sql, sql=...) - read-only SQL for aggregation and multi-hop statistics.\n"
        "CONTESTED DATA RULE: if action=node shows a 'DATA CAUTION' block, or search shows ⚠N, "
        "the value is disputed. Before citing it, call action=contradictions and disclose the "
        "verdict + adopted value + ledger row (or state the verdict is pending). Never present a "
        "flagged number as settled fact.\n"
        "Include the key node keys and source papers in the answer so they can be verified."
    )
