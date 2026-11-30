"""知识图谱查询层：导入 → schema → 搜索 → 节点 → 邻居 → 只读 SQL。

不依赖真实的 97MB 图谱库：这里用一个小样本目录（2 个 nodes + 2 个 edges 文件）
跑完整导入流程，验证的是**逻辑**而不是那份数据。
真实规模的验收在 `scripts/import_graph.py --check` 与端到端里做。

重点测三类容易出错的地方：
1. 名字抽取（有的标签有 *_name，有的只能拿 key 当名，Experiment 靠拼）；
2. 体积控制（113 个属性的 Catalyst 不能整段吐给模型）；
3. 只读防护（库以 mode=ro 打开 + SQL 白名单，两道都要拦得住）。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app import graph
from app.config import settings

ROOT = Path(__file__).resolve().parents[1]


def _load_importer():
    spec = importlib.util.spec_from_file_location(
        "import_graph", ROOT / "scripts" / "import_graph.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gdb(tmp_path, monkeypatch):
    """造一个迷你图谱导出目录，导入到 tmp/data/graph，再把 settings 指过去。"""
    src = tmp_path / "graph_export"
    src.mkdir()

    (src / "nodes_Paper.json").write_text(json.dumps({
        "label": "Paper", "key_field": "paper_id",
        "nodes": [
            {"label": "Paper", "props": {"paper_id": "P1", "title": "Fenton 降解四环素", "doi": "10.1/x"}},
            {"label": "Paper", "props": {"paper_id": "P2", "title": "CuO 催化臭氧氧化", "doi": ""}},
        ],
    }, ensure_ascii=False), encoding="utf-8")

    (src / "nodes_Catalyst.json").write_text(json.dumps({
        "label": "Catalyst", "key_field": "catalyst_key",
        "nodes": [
            {"label": "Catalyst", "props": {
                "catalyst_key": "P1::C1", "paper_id": "P1", "catalyst_name": "Fe3O4",
                "metal_elements_value": "Fe", "note_raw": "x" * 400}},
            {"label": "Catalyst", "props": {
                "catalyst_key": "P2::C1", "paper_id": "P2", "catalyst_name": "CuO"}},
            {"label": "Catalyst", "props": {
                "catalyst_key": "P2::C2", "paper_id": "P2", "catalyst_name": "CuO"}},
        ],
    }, ensure_ascii=False), encoding="utf-8")

    (src / "nodes_Experiment.json").write_text(json.dumps({
        "label": "Experiment", "key_field": "experiment_key",
        "nodes": [{"label": "Experiment", "props": {
            "experiment_key": "P1::E1", "paper_id": "P1", "experiment_id": "E1",
            "pollutant_name": "四环素", "oxidant_type": "H2O2"}}],
    }, ensure_ascii=False), encoding="utf-8")

    (src / "edges_HAS_CATALYST.json").write_text(json.dumps({
        "type": "HAS_CATALYST", "from_label": "Paper", "from_key": "paper_id",
        "to_label": "Catalyst", "to_key": "catalyst_key",
        "edges": [
            {"from_key": "P1", "to_key": "P1::C1", "props": {}},
            {"from_key": "P2", "to_key": "P2::C1", "props": {}},
        ],
    }, ensure_ascii=False), encoding="utf-8")

    (src / "edges_USES_CATALYST.json").write_text(json.dumps({
        "type": "USES_CATALYST", "from_label": "Experiment", "to_label": "Catalyst",
        "edges": [{"from_key": "P1::E1", "to_key": "P1::C1", "props": {}}],
    }, ensure_ascii=False), encoding="utf-8")

    out = tmp_path / "data" / "graph" / "truthcross.sqlite"
    mod = _load_importer()
    mod.import_graph(src, out)
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    assert graph.available()
    return tmp_path


def test_import_counts_and_names(gdb):
    s = graph.stats()
    assert s["labels"] == {"Catalyst": 3, "Paper": 2, "Experiment": 1}
    assert s["rels"] == {"HAS_CATALYST": 2, "USES_CATALYST": 1}

    # 名字抽取：有 *_name 用 *_name；Experiment 靠"污染物 · 氧化剂 · 编号"拼
    out = graph.search_nodes("四环素")
    assert "四环素 · H2O2 · E1" in out
    # key 也要能搜（模型经常直接给 paper_id）
    assert "P1::C1" in graph.search_nodes("P1::C1")


def test_schema_lists_labels_and_tables(gdb):
    text = graph.schema_text()
    assert "Catalyst" in text and "HAS_CATALYST" in text
    assert "nodes / edges" in text
    # 必须告诉模型"先搜再查"，否则它会自己编 key
    assert "graph_search" in text


def test_search_aggregates_duplicates(gdb):
    """同名节点（CuO 两个）要合并成一行并标数量，不能让模型看重复行。"""
    out = graph.search_nodes("CuO")
    assert out.count("CuO") >= 1
    assert "×2" in out          # 两个同名 Catalyst
    assert "Catalyst 2" in out  # 顶部按标签统计


def test_search_no_hit_is_actionable(gdb):
    out = graph.search_nodes("不存在的物质")
    assert "没有匹配" in out and "graph_schema" in out


def test_node_detail_clips_huge_props(gdb):
    out = graph.node_detail("P1::C1")
    assert "Fe3O4" in out and "metal_elements_value" in out
    # 400 字的 note_raw 必须被截断，否则 113 属性的节点会吃满上下文
    assert "…" in out and len(out) < graph.MAX_TEXT + 200
    # 关联按关系类型聚合（HAS_CATALYST 是入边、USES_CATALYST 是入边）
    assert "HAS_CATALYST(in)" in out


def test_node_missing_key_hints(gdb):
    assert "graph_search" in graph.node_detail("nope")


def test_neighbors_direction(gdb):
    out = graph.neighbors("P1::C1")
    assert "HAS_CATALYST" in out and "USES_CATALYST" in out
    out = graph.neighbors("P1::C1", direction="out")
    assert "HAS_CATALYST" not in out


def test_query_allows_select(gdb):
    out = graph.read_query("SELECT label, COUNT(*) c FROM nodes GROUP BY label")
    assert "Catalyst" in out


def test_query_blocks_writes(gdb):
    for bad in [
        "DELETE FROM nodes",
        "UPDATE nodes SET name='x'",
        "DROP TABLE nodes",
        "SELECT 1; DROP TABLE nodes",
        "PRAGMA table_info(nodes)",
        "ATTACH DATABASE 'x' AS y",
    ]:
        out = graph.read_query(bad)
        assert "只允许" in out or "写操作" in out, f"没拦住：{bad} -> {out}"


def test_query_survives_bad_sql(gdb):
    out = graph.read_query("SELECT * FROM 不存在的表")
    assert "执行失败" in out and "nodes" in out


def test_db_is_opened_readonly(gdb, tmp_path):
    """白名单是"不让人误写"，mode=ro 是"写不进去"——两层都要在。"""
    import sqlite3

    with pytest.raises(sqlite3.OperationalError):
        with graph._connect() as conn:
            conn.execute("DELETE FROM nodes")


def test_prompt_section_only_when_db_exists(gdb, monkeypatch):
    assert "TruthCross" in graph.prompt_section()
    monkeypatch.setattr(settings, "data_dir", str(gdb / "empty"))
    assert graph.prompt_section() == ""      # 没库就不给模型一个查不了的入口


def test_tools_report_readonly_risk():
    """图谱工具必须是 0 风险：只读模式下也要能查文献（科研场景的常识）。"""
    from app import permissions

    for name in ["graph_schema", "graph_search", "graph_node", "graph_neighbors", "graph_query"]:
        assert permissions.classify(name) == 0


def test_tools_in_registry_and_spec():
    """工具要真的进主工具表与渲染意图表，否则前端卡片拿不到 label。"""
    from app.tools import TOOLS, describe_tools

    names = [t.name for t in TOOLS]
    for n in ["graph_schema", "graph_search", "graph_node", "graph_neighbors", "graph_query"]:
        assert n in names
    specs = {s["name"]: s for s in describe_tools()}
    for n in ["graph_schema", "graph_search"]:
        assert specs[n]["label"] and specs[n]["intent"] == "search"
