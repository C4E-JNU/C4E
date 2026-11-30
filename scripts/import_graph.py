"""TruthCross 图谱导入器：把 graph_export 的 nodes_*/edges_* JSON 灌进 SQLite。

为什么不是 Neo4j
----------------
主流做"让智能体查图谱"有两条路：
1. 跑一个 Neo4j + 官方 `mcp-neo4j-cypher`，让模型写 Cypher；
2. 把图落进手边的库（SQLite/Postgres），给模型一组**受控查询工具**。
   官方 `mcp-server-sqlite` 就是这个思路：列库 → 描述表 → 只读查询，三件套。

本项目定位是"单机、零外部服务、一个 SQLite 文件搞定"，所以选第 2 条：
46k 节点 / 101k 边放在一个 SQLite 里，`graph_*` 工具直接查，不需要用户装 Java 和 Neo4j。
Cypher 那套留了个口子：`graph_query` 只允许 SELECT，视图按"点/边"的表结构暴露，
模型想"写 Cypher"其实是写 SQL——这是**能力等价、部署成本更低**的取舍，不是偷懒。

表结构
------
nodes(id, label, key, name, props)  —— props 存完整 JSON，name 是给人看/给模型搜的一行
edges(id, type, src_label, src_key, dst_label, dst_key, props)
UNIQUE(label,key) 保证同一个 label 下业务主键唯一（原数据里 Paper 的 paper_id 是全局唯一的，
但 Catalyst 的 catalyst_key 才是，不能混用）。

名字怎么来
----------
原始数据里只有一部分 label 自带 `*_name`/`title`（Catalyst/Paper/Pollutant…），其余
（Agitation/Medium/Phase…）的 key_field 值本身就是人读的名字（"stirring"、"buffer solution"）。
所以 `_name_of()` 按 label 优先取语义字段，取不到就用 key，再不行拼几个关键属性。
**name 只影响搜索与显示，不改 props** —— 原始属性一个不缺地留在 props 里。

用法
----
    python scripts/import_graph.py                      # 用默认路径
    python scripts/import_graph.py --src <目录> --out data/graph/truthcross.sqlite
    python scripts/import_graph.py --check              # 只打印规模，不写库
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_SRC = (
    r"D:\开始(D)\text mining\论文内容\稿件与支持信息最终版本\待提交_ACS_Catalysis"
    r"\TruthCross_ACS_Submission_20261103\Truthcross\05_Supporting_Data"
    r"\schema data and score\graph_export"
)
DEFAULT_OUT = "data/graph/truthcross.sqlite"

# 每个 label 用哪个属性当显示名（按优先级）。没列的走 key 值。
NAME_FIELDS: dict[str, tuple[str, ...]] = {
    "Paper": ("title",),
    "Catalyst": ("catalyst_name",),
    "Chemical": ("canonical_name",),
    "Journal": ("canonical_name",),
    "Pollutant": ("name",),
    "Element": ("name",),
    "Phase": ("phase",),
    "Support": ("support",),
    "Medium": ("medium",),
    "Oxidant": ("oxidant",),
    "Morphology": ("morphology",),
    "Defect": ("defect",),
    "Form": ("form",),
    "FunctionalGroup": ("functional_group",),
    "Agitation": ("agitation",),
    "LightCondition": ("light_condition",),
    "KineticsModel": ("model",),
    "ProcessMode": ("process_mode",),
    "CharacterizationMethod": ("method",),
    "CoexistingSubstance": ("substance",),
    "PollutantClass": ("pollutant_class",),
    "ROSType": ("ros_type",),
    "InteractionType": ("tag",),
    "SynthesisFlow": ("value",),
    "TreatmentFlow": ("value",),
}

DDL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=OFF;

CREATE TABLE IF NOT EXISTS nodes (
    id    INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    key   TEXT NOT NULL,
    name  TEXT NOT NULL,
    props TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edges (
    id        INTEGER PRIMARY KEY,
    type      TEXT NOT NULL,
    src_label TEXT NOT NULL,
    src_key   TEXT NOT NULL,
    dst_label TEXT NOT NULL,
    dst_key   TEXT NOT NULL,
    props     TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS meta (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
"""

INDEXES = """
CREATE UNIQUE INDEX IF NOT EXISTS ux_nodes_label_key ON nodes(label, key);
CREATE INDEX IF NOT EXISTS ix_nodes_key        ON nodes(key);
CREATE INDEX IF NOT EXISTS ix_nodes_label_name ON nodes(label, name);
CREATE INDEX IF NOT EXISTS ix_edges_type_src   ON edges(type, src_key);
CREATE INDEX IF NOT EXISTS ix_edges_type_dst   ON edges(type, dst_key);
CREATE INDEX IF NOT EXISTS ix_edges_src        ON edges(src_key);
CREATE INDEX IF NOT EXISTS ix_edges_dst        ON edges(dst_key);
"""


def _name_of(label: str, key: str, props: dict[str, Any]) -> str:
    """给人看/给模型搜的一行名字。取不到语义字段就退回 key。"""
    for field in NAME_FIELDS.get(label, ()):
        v = props.get(field)
        if v not in (None, "", [], {}):
            return str(v).strip()[:200]
    # Experiment：没有名字，靠"污染物 + 氧化剂"才认得出来
    if label == "Experiment":
        bits = [props.get("pollutant_name"), props.get("oxidant_type"), props.get("experiment_id")]
        text = " · ".join(str(b).strip() for b in bits if b not in (None, ""))
        if text:
            return text[:200]
    # VariableExperiment：变量对照，名字是"参数=取值 · 指标"
    if label == "VariableExperiment":
        bits = [
            f"{props.get('variable_parameter')}={props.get('level_raw')}"
            if props.get("level_raw") not in (None, "") else str(props.get("variable_parameter") or ""),
            props.get("metric_name"),
        ]
        text = " · ".join(b for b in bits if b and b != "None")
        if text:
            return text[:200]
    if label == "Curve":
        bits = [props.get("curve_label"), props.get("metric"), props.get("ref")]
        text = " · ".join(str(b).strip() for b in bits if b not in (None, ""))
        if text:
            return text[:200]
    if label == "Contradiction":
        bits = [props.get("severity"), props.get("location"), props.get("conflicting_value")]
        text = " · ".join(str(b).strip() for b in bits if b not in (None, ""))
        if text:
            return text[:200]
    if label == "StabilityRecord":
        bits = [props.get("cycle_count_raw"), props.get("efficiency_retention_raw")]
        text = " · ".join(str(b).strip() for b in bits if b not in (None, ""))
        exp = str(props.get("experiment_key") or "").split("::")[-1]
        head = f"稳定性 {exp}" if exp else "稳定性"
        return (f"{head} · {text}" if text else head)[:200]
    return str(key)[:200]


def import_graph(src: Path, out: Path, check_only: bool = False) -> dict[str, Any]:
    node_files = sorted(src.glob("nodes_*.json"))
    edge_files = sorted(src.glob("edges_*.json"))
    if not node_files:
        raise SystemExit(f"没找到 nodes_*.json：{src}")

    t0 = time.time()
    counts: dict[str, int] = {}
    rel_counts: dict[str, int] = {}

    if check_only:
        n = e = 0
        for f in node_files:
            d = json.loads(f.read_text(encoding="utf-8"))
            counts[d.get("label") or f.stem] = len(d.get("nodes") or [])
            n += len(d.get("nodes") or [])
        for f in edge_files:
            d = json.loads(f.read_text(encoding="utf-8"))
            rel_counts[d.get("type") or f.stem] = len(d.get("edges") or [])
            e += len(d.get("edges") or [])
        return {"nodes": n, "edges": e, "labels": counts, "rels": rel_counts,
                "seconds": round(time.time() - t0, 1)}

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".building")
    for p in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
        if p.exists():
            p.unlink()

    conn = sqlite3.connect(tmp)
    conn.executescript(DDL)
    nid = 0
    node_rows = []
    for f in node_files:
        d = json.loads(f.read_text(encoding="utf-8"))
        label = d.get("label") or f.stem.replace("nodes_", "")
        ns = d.get("nodes") or []
        counts[label] = len(ns)
        for item in ns:
            props = item.get("props") or {}
            key = str(props.get(d.get("key_field") or "") or item.get("key") or "")
            if not key:
                # 极少数节点可能缺主键：用 label+序号兜底，宁可怪异也不要丢数据
                key = f"{label}#{nid}"
            nid += 1
            node_rows.append((nid, label, key, _name_of(label, key, props),
                              json.dumps(props, ensure_ascii=False, separators=(",", ":"))))
        if len(node_rows) >= 5000:
            conn.executemany("INSERT OR REPLACE INTO nodes VALUES (?,?,?,?,?)", node_rows)
            node_rows.clear()
    if node_rows:
        conn.executemany("INSERT OR REPLACE INTO nodes VALUES (?,?,?,?,?)", node_rows)

    eid = 0
    edge_rows = []
    for f in edge_files:
        d = json.loads(f.read_text(encoding="utf-8"))
        rel = d.get("type") or f.stem.replace("edges_", "")
        es = d.get("edges") or []
        rel_counts[rel] = len(es)
        # 有些文件的顶层 from_label 是占位符（"paper_id"），真实 label 得从边上取
        top_src = d.get("from_label") or ""
        top_dst = d.get("to_label") or ""
        for item in es:
            eid += 1
            edge_rows.append((
                eid, rel,
                str(item.get("from_label") or top_src or ""),
                str(item.get("from_key") or ""),
                str(item.get("to_label") or top_dst or ""),
                str(item.get("to_key") or ""),
                json.dumps(item.get("props") or {}, ensure_ascii=False, separators=(",", ":")),
            ))
        if len(edge_rows) >= 20000:
            conn.executemany("INSERT INTO edges VALUES (?,?,?,?,?,?,?)", edge_rows)
            edge_rows.clear()
    if edge_rows:
        conn.executemany("INSERT INTO edges VALUES (?,?,?,?,?,?,?)", edge_rows)

    conn.executescript(INDEXES)
    meta = {
        "source": str(src),
        "nodes": str(sum(counts.values())),
        "edges": str(sum(rel_counts.values())),
        "labels": json.dumps(counts, ensure_ascii=False),
        "rels": json.dumps(rel_counts, ensure_ascii=False),
        "imported_at": str(int(time.time())),
    }
    conn.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", list(meta.items()))
    conn.commit()
    conn.execute("PRAGMA optimize")
    conn.close()

    # 先删旧库再改名：Windows 上直接 rename 覆盖会失败
    for p in (out, Path(str(out) + "-wal"), Path(str(out) + "-shm")):
        if p.exists():
            p.unlink()
    os.replace(tmp, out)

    return {"nodes": sum(counts.values()), "edges": sum(rel_counts.values()),
            "labels": counts, "rels": rel_counts, "out": str(out),
            "size_mb": round(out.stat().st_size / 1048576, 1),
            "seconds": round(time.time() - t0, 1)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="导入 TruthCross 图谱到 SQLite")
    ap.add_argument("--src", default=os.environ.get("TRUTHCROSS_GRAPH", DEFAULT_SRC))
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--check", action="store_true", help="只统计，不写库")
    args = ap.parse_args(argv)

    src = Path(args.src)
    if not src.exists():
        print(f"源目录不存在：{src}", file=sys.stderr)
        return 2
    r = import_graph(src, Path(args.out), check_only=args.check)
    if args.check:
        print(f"节点 {r['nodes']}  边 {r['edges']}  耗时 {r['seconds']}s")
        print("节点标签：", ", ".join(f"{k}={v}" for k, v in sorted(r["labels"].items())))
        print("关系类型：", ", ".join(f"{k}={v}" for k, v in sorted(r["rels"].items())))
        return 0
    print(f"已写入 {r['out']}")
    print(f"节点 {r['nodes']}  边 {r['edges']}  库大小 {r['size_mb']}MB  耗时 {r['seconds']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
