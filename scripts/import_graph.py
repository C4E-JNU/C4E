# -*- coding: utf-8 -*-
"""Import the curated TruthCross ``graph_export`` JSON into SQLite, or restore the bundle.

The repository ships a compressed copy of the graph at
``backend/bundled/truthcross.sqlite.gz``. The agent uses that copy automatically
(first query decompresses it into ``workspace/graph/truthcross.sqlite``), so this
script is only needed to rebuild or refresh the bundle from the source export.

Schema
------
nodes(id, label, key, name, props) - props holds the full JSON; name is searchable.
edges(id, type, src_label, src_key, dst_label, dst_key, props)
UNIQUE(label, key) keeps business keys unique within a label.

Usage
-----
    python scripts/import_graph.py --check
    python scripts/import_graph.py --src <graph_export dir>
    python scripts/import_graph.py --from-bundle --out workspace/graph/truthcross.sqlite
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BUNDLED_DB_GZ = ROOT / "backend" / "bundled" / "truthcross.sqlite.gz"

# Hardcoded location of the curated local graph export (the TruthCross supporting data).
DEFAULT_SRC = str(Path(
    "D:\\", "开始(D)", "text mining", "论文内容",
    "稿件与支持信息最终版本", "待提交_ACS_Catalysis",
    "TruthCross_ACS_Submission_20261103", "Truthcross",
    "05_Supporting_Data", "schema data and score", "graph_export"
))
DEFAULT_OUT = "workspace/graph/truthcross.sqlite"

NAME_FIELDS: dict[str, tuple[str, ...]] = {
    "Paper": ("title",), "Catalyst": ("catalyst_name",),
    "Chemical": ("canonical_name",), "Journal": ("canonical_name",),
    "Pollutant": ("name",), "Element": ("name",), "Phase": ("phase",),
    "Support": ("support",), "Medium": ("medium",), "Oxidant": ("oxidant",),
    "Morphology": ("morphology",), "Defect": ("defect",), "Form": ("form",),
    "FunctionalGroup": ("functional_group",), "Agitation": ("agitation",),
    "LightCondition": ("light_condition",), "KineticsModel": ("model",),
    "ProcessMode": ("process_mode",), "CharacterizationMethod": ("method",),
    "CoexistingSubstance": ("substance",), "PollutantClass": ("pollutant_class",),
    "ROSType": ("ros_type",), "InteractionType": ("tag",),
    "SynthesisFlow": ("value",), "TreatmentFlow": ("value",),
}

# Props mirrored into the FTS 'stash' column at build time. This is the single
# source of truth for which properties are full-text searchable: the query tool
# (backend/tools/local_graph.py) searches this index via MATCH and does not keep
# its own copy of the list. Adding a field here and rebuilding the bundle is all
# that is needed to make it searchable.
SEARCH_PROPS: dict[str, tuple[str, ...]] = {
    "Paper": ("authors", "doi", "journal", "title"),
    "Catalyst": ("catalyst_name", "form", "phase", "support", "precursor"),
    "Contradiction": ("text_quote", "conflicting_value", "location", "reason",
                      "field", "severity_label", "resolution"),
    "VariableExperiment": ("metric_raw", "metric_name", "variable_parameter", "fixed_conditions"),
    "Curve": ("ref", "curve_label", "metric", "x_unit", "y_unit"),
    "StabilityRecord": ("stability_conclusion", "structure_after_rxn", "regeneration_method"),
    "Experiment": ("pollutant_name", "oxidant_name"),
}


def _stash_of(label: str, key: str, props: dict[str, Any]) -> str:
    parts: list[str] = [str(key)]
    for fld in SEARCH_PROPS.get(label, ()):
        v = props.get(fld)
        if v not in (None, "", [], {}):
            parts.append(str(v))
    return " ".join(parts)[:4000]


DDL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=OFF;
CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY, label TEXT NOT NULL, key TEXT NOT NULL,
    name TEXT NOT NULL, props TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS edges (
    id INTEGER PRIMARY KEY, type TEXT NOT NULL, src_label TEXT NOT NULL,
    src_key TEXT NOT NULL, dst_label TEXT NOT NULL, dst_key TEXT NOT NULL,
    props TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
-- FTS5 trigram index for fast substring search (including CJK and symbols).
-- The graph is immutable after build, so no external-content triggers are needed.
-- Columns are stored inside the FTS table (no content= option) so name/key/stash
-- remain readable after a cold open from the distributed bundle.
-- rowid is aligned with nodes.id at insert time.
CREATE VIRTUAL TABLE IF NOT EXISTS node_fts USING fts5(
    name, key, stash, tokenize='trigram');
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
    for field in NAME_FIELDS.get(label, ()):
        v = props.get(field)
        if v not in (None, "", [], {}):
            return str(v).strip()[:200]
    if label == "Experiment":
        bits = [props.get("pollutant_name"), props.get("oxidant_type"), props.get("experiment_id")]
        text = " · ".join(str(b).strip() for b in bits if b not in (None, ""))
        if text:
            return text[:200]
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
        head = f"Stability {exp}" if exp else "Stability"
        return (f"{head} · {text}" if text else head)[:200]
    return str(key)[:200]


def import_graph(src: Path, out: Path, check_only: bool = False) -> dict[str, Any]:
    node_files = sorted(src.glob("nodes_*.json"))
    edge_files = sorted(src.glob("edges_*.json"))
    if not node_files:
        raise SystemExit(f"No nodes_*.json found in {src}")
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
    node_rows: list[tuple] = []
    fts_rows: list[tuple] = []
    for f in node_files:
        d = json.loads(f.read_text(encoding="utf-8"))
        label = d.get("label") or f.stem.replace("nodes_", "")
        ns = d.get("nodes") or []
        counts[label] = len(ns)
        for item in ns:
            props = item.get("props") or {}
            key = str(props.get(d.get("key_field") or "") or item.get("key") or "")
            if not key:
                key = f"{label}#{nid}"
            nid += 1
            name = _name_of(label, key, props)
            node_rows.append((nid, label, key, name,
                              json.dumps(props, ensure_ascii=False, separators=(",", ":"))))
            fts_rows.append((nid, name, key, _stash_of(label, key, props)))
        if len(node_rows) >= 5000:
            conn.executemany("INSERT OR REPLACE INTO nodes VALUES (?,?,?,?,?)", node_rows)
            conn.executemany("INSERT INTO node_fts(rowid,name,key,stash) VALUES (?,?,?,?)", fts_rows)
            node_rows.clear()
            fts_rows.clear()
    if node_rows:
        conn.executemany("INSERT OR REPLACE INTO nodes VALUES (?,?,?,?,?)", node_rows)
        conn.executemany("INSERT INTO node_fts(rowid,name,key,stash) VALUES (?,?,?,?)", fts_rows)
    eid = 0
    edge_rows: list[tuple] = []
    for f in edge_files:
        d = json.loads(f.read_text(encoding="utf-8"))
        rel = d.get("type") or f.stem.replace("edges_", "")
        es = d.get("edges") or []
        rel_counts[rel] = len(es)
        top_src, top_dst = d.get("from_label") or "", d.get("to_label") or ""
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
        "source": str(src), "nodes": str(sum(counts.values())),
        "edges": str(sum(rel_counts.values())),
        "labels": json.dumps(counts, ensure_ascii=False),
        "rels": json.dumps(rel_counts, ensure_ascii=False),
        "imported_at": str(int(time.time())),
    }
    conn.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", list(meta.items()))
    conn.commit()
    conn.execute("PRAGMA optimize")
    conn.close()
    for p in (out, Path(str(out) + "-wal"), Path(str(out) + "-shm")):
        if p.exists():
            p.unlink()
    os.replace(tmp, out)
    return {"nodes": sum(counts.values()), "edges": sum(rel_counts.values()),
            "labels": counts, "rels": rel_counts, "out": str(out),
            "size_mb": round(out.stat().st_size / 1048576, 1),
            "seconds": round(time.time() - t0, 1)}


def restore_bundle(out: Path) -> dict[str, Any]:
    if not BUNDLED_DB_GZ.exists():
        raise SystemExit(f"Bundled graph not found: {BUNDLED_DB_GZ}")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".sqlite.extracting")
    with gzip.open(BUNDLED_DB_GZ, "rb") as src, open(tmp, "wb") as dst:
        shutil.copyfileobj(src, dst, length=1024 * 1024)
    for p in (out, Path(str(out) + "-wal"), Path(str(out) + "-shm")):
        if p.exists():
            p.unlink()
    os.replace(tmp, out)
    return {"out": str(out), "size_mb": round(out.stat().st_size / 1048576, 1)}


def package_bundle(db_path: Path, out: Path | None = None) -> dict[str, Any]:
    """Compress a built database into the shipped bundle with a clean gzip header.

    Uses gzip.GzipFile(filename=...) so the embedded name is the final bundle
    name, not a leftover '*.new' temp name, and mtime=0 for reproducible output.
    """
    dest = out or BUNDLED_DB_GZ
    if not db_path.is_file():
        raise SystemExit(f"Database to bundle not found: {db_path}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".gz.new")
    with db_path.open("rb") as src, tmp.open("wb") as raw:
        with gzip.GzipFile(filename=dest.name, mode="wb", fileobj=raw,
                           compresslevel=9, mtime=0) as gz:
            shutil.copyfileobj(src, gz, length=1024 * 1024)
    os.replace(tmp, dest)
    return {"out": str(dest), "size_mb": round(dest.stat().st_size / 1048576, 2)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import the TruthCross graph into SQLite")
    ap.add_argument("--src", default=os.environ.get("TRUTHCROSS_GRAPH", DEFAULT_SRC))
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--check", action="store_true", help="count only; do not write the database")
    ap.add_argument("--from-bundle", action="store_true",
                    help="restore the database from backend/bundled/truthcross.sqlite.gz")
    ap.add_argument("--bundle", action="store_true",
                    help="after building/using --out, package it into backend/bundled/truthcross.sqlite.gz")
    args = ap.parse_args(argv)
    out = Path(args.out)
    if args.from_bundle:
        r = restore_bundle(out)
        print(f"Restored bundled graph to {r['out']} ({r['size_mb']} MB)")
        return 0
    src = Path(args.src)
    if not src.exists():
        print(f"Source directory does not exist: {src}", file=sys.stderr)
        return 2
    r = import_graph(src, out, check_only=args.check)
    if args.check:
        print(f"Nodes {r['nodes']}  Edges {r['edges']}  Time {r['seconds']}s")
        return 0
    print(f"Wrote {r['out']}")
    print(f"Nodes {r['nodes']}  Edges {r['edges']}  Size {r['size_mb']} MB  Time {r['seconds']}s")
    if args.bundle:
        b = package_bundle(out)
        print(f"Bundled to {b['out']} ({b['size_mb']} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
