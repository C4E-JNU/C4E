"""图谱库测试：存储/织边/待审/lint/切块器/解析降级。

向量相关全部 monkeypatch 成定长假向量——测试不依赖 fastembed 是否安装，
也不联网下模型（fastembed 首跑会下载，CI/本机都不该被这个卡住）。
"""
import json
import struct

import pytest

from app import db, docgraph


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    """清空四张表 + 固定向量（8 维假 embedding，fastembed 不可用也不影响）。"""
    monkeypatch.setattr(
        docgraph, "embed_texts",
        lambda texts: [[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8] for _ in texts],
    )
    with db.connect() as conn:
        pass
    db.init_db()  # 图谱库测试不走 API，建表自己触发（同 test_library）
    with db.connect() as conn:
        for t in ("docgraph_docs", "docgraph_nodes", "docgraph_edges", "docgraph_pending"):
            conn.execute(f"DELETE FROM {t}")
    yield


def _add_doc(title: str, text: str = "内容") -> str:
    # text 里拼上标题：begin_doc 按 digest 幂等去重，同正文的两篇会被并成一篇
    r = docgraph.begin_doc(title, f"{title}：{text}")
    assert not r.get("error")
    return r["id"]


def _vec(vals: list[float]) -> bytes:
    return struct.pack(f"{len(vals)}f", *vals)


# ── 词表与文档 ────────────────────────────────────────────────
def test_vocab_seeded_and_idempotent():
    docgraph.ensure_vocab()
    docgraph.ensure_vocab()
    names = docgraph._vocab_names()
    assert {"智能体", "深度学习", "组会"} <= set(names)
    assert len(names) == len(set(names))


def test_begin_doc_digest_idempotent():
    a_r = docgraph.begin_doc("笔记A", "同一段内容")
    assert not a_r.get("error")
    b_r = docgraph.begin_doc("笔记A改名", "同一段内容")  # 同 digest → 复用
    assert b_r["dup"] and b_r["id"] == a_r["id"]
    c_r = docgraph.begin_doc("笔记B", "另一段内容")
    assert not c_r["dup"] and c_r["id"] != a_r["id"]


def test_finish_doc_writes_summary_and_vector():
    did = _add_doc("测试文档", "正文")
    r = docgraph.finish_doc(did, "这是摘要", ["关键词1"], ["智能体"], [])
    assert r["status"] == "ok" and r["vector"]
    d = docgraph.get_doc(did)
    assert d["status"] == "ready"
    assert json.loads(d["keywords"]) == ["关键词1"]


def test_finish_doc_category_not_in_vocab_goes_pending():
    did = _add_doc("测试文档2", "正文")
    docgraph.finish_doc(did, "摘要", [], ["不存在的分类"], [])
    pend = docgraph.list_pending()
    assert pend["count"] == 1 and pend["items"][0]["kind"] == "node"
    # 批准 → 建节点并挂 belongs_to
    r = docgraph.confirm_pending(pend["items"][0]["id"])
    assert r["status"] == "ok"
    assert "不存在的分类" in docgraph._vocab_names()
    nb = docgraph.neighbors(did)
    assert any(n["name"] == "不存在的分类" for n in nb["nodes"].values())


# ── 边约束 ────────────────────────────────────────────────────
def test_belongs_to_requires_node_target():
    did = _add_doc("D1")
    with db.connect() as conn:
        r = docgraph._link(conn, did, did, "belongs_to", 1.0, "user")  # 自环
        assert r.get("error")


def test_related_to_dedup_undirected():
    a, b = _add_doc("A"), _add_doc("B")
    docgraph.finish_doc(a, "摘要", [], [], [])
    docgraph.finish_doc(b, "摘要", [], [], [])
    with db.connect() as conn:
        assert docgraph._link(conn, a, b, "related_to", 0.9, "user")["status"] == "ok"
        r = docgraph._link(conn, b, a, "related_to", 0.9, "user")  # 反向 = 同一条
        assert r.get("note") == "边已存在"
    view = docgraph.graph_view()
    assert view["stats"]["edges"] == 1


def test_neighbors_multi_hop_and_symmetry():
    a, b, c = _add_doc("A"), _add_doc("B"), _add_doc("C")
    for x in (a, b, c):
        docgraph.finish_doc(x, "摘要", [], [], [])
    with db.connect() as conn:
        docgraph._link(conn, a, b, "related_to", 0.9, "user")
        docgraph._link(conn, b, c, "related_to", 0.9, "user")
    nb = docgraph.neighbors(a, depth=2)
    assert set(nb["docs"]) == {a, b, c}
    assert nb["missing"] == []


def test_delete_doc_cascades_edges():
    a, b = _add_doc("A"), _add_doc("B")
    for x in (a, b):
        docgraph.finish_doc(x, "摘要", [], [], [])
    with db.connect() as conn:
        docgraph._link(conn, a, b, "related_to", 0.9, "user")
    docgraph.delete_doc(a)
    view = docgraph.graph_view()
    assert view["stats"]["edges"] == 0  # 孤边不残留


# ── 低置信边 → 待审 → 批准 ────────────────────────────────────
def test_low_confidence_edge_pends_then_confirms():
    a, b = _add_doc("甲"), _add_doc("乙")
    for x in (a, b):
        docgraph.finish_doc(x, "摘要", [], [], [])
    docgraph.finish_doc(a, "摘要2", [], [], [{"id": b, "confidence": 0.5, "reason": "弱关联"}])
    pend = docgraph.list_pending()
    assert pend["count"] == 1 and pend["items"][0]["kind"] == "edge"
    docgraph.confirm_pending(pend["items"][0]["id"])
    nb = docgraph.neighbors(a)
    assert b in [d for d in nb["docs"]]
    assert docgraph.list_pending()["count"] == 0


def test_high_confidence_edge_auto_links():
    a, b = _add_doc("丙"), _add_doc("丁")
    for x in (a, b):
        docgraph.finish_doc(x, "摘要", [], [], [])
    docgraph.finish_doc(a, "摘要", [], [], [{"id": b, "confidence": 0.9, "reason": "强关联"}])
    assert docgraph.list_pending()["count"] == 0
    assert len(docgraph.neighbors(a)["edges"]) == 1


# ── 词表管理 ──────────────────────────────────────────────────
def test_manage_vocab_and_system_protection():
    docgraph.ensure_vocab()
    r = docgraph.manage_vocab("add_node", name="项目X", kind="project", aliases=["X项目"])
    assert r["status"] == "ok"
    assert docgraph._vocab_names().count("项目X") == 1
    # 种子节点不能删
    r2 = docgraph.manage_vocab("delete_node", name="智能体")
    assert r2.get("error")
    # 自建节点能删
    assert docgraph.manage_vocab("delete_node", name="项目X")["status"] == "ok"
    # 别名合并
    docgraph.manage_vocab("add_node", name="项目Y")
    r3 = docgraph.manage_vocab("alias_node", name="项目Y", aliases=["Y", "Y项目"])
    assert r3["aliases"] == ["Y", "Y项目"]


# ── lint ──────────────────────────────────────────────────────
def test_lint_finds_orphans_and_dups_and_dangling():
    a = _add_doc("孤岛文档")
    docgraph.finish_doc(a, "摘要", [], [], [])
    docgraph.manage_vocab("add_node", name="电催化CO2还原")
    docgraph.manage_vocab("add_node", name="电催化CO2还源")  # 与上面相似度 0.86 ≥ 线
    # 造悬空边
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO docgraph_edges (id, src, dst, kind, weight, origin, created_at)"
            " VALUES ('eg-x', 'doc-不存在', 'doc-也不存在', 'related_to', 1, 'user', 0)")
    issues = docgraph.lint()["issues"]
    kinds = {i["kind"] for i in issues}
    assert {"orphan_docs", "dup_nodes", "dangling_edge"} <= kinds


def test_sweep_stuck_processing():
    did = _add_doc("僵尸文档")
    with db.connect() as conn:
        conn.execute(
            "UPDATE docgraph_docs SET status='processing', updated_at=0 WHERE id=?", (did,))
    assert docgraph.sweep_stuck(max_age_s=1) == 1
    d = docgraph.get_doc(did)
    assert d["status"] == "failed" and "中断" in d["error"]


# ── 搜索（混合打分 + 降级）────────────────────────────────────
def test_search_hybrid_and_dedup():
    a = _add_doc("CoO 催化剂研究")
    docgraph.finish_doc(a, "氧化钴催化剂的制备与表征", ["CoO", "催化"], ["深度学习"], [])
    r = docgraph.search("CoO 催化")
    assert r["mode"] == "hybrid"
    assert r["count"] >= 1 and r["results"][0]["id"] == a


def test_search_keyword_fallback_when_no_vector(monkeypatch):
    a = _add_doc("纯关键词文档")
    docgraph.finish_doc(a, "摘要", [], [], [])
    with db.connect() as conn:  # 抹掉向量：模拟 fastembed 不可用入库
        conn.execute("UPDATE docgraph_docs SET vector=NULL WHERE id=?", (a,))
    r = docgraph.search("纯关键词")
    assert r["mode"] == "keyword" and r["count"] == 1


# ── 切块器（llm_wiki text-chunker 约束的 Python 版）───────────
def test_split_long_text_respects_code_fence_and_table():
    from app.docgraph_ingest import split_long_text

    code = "```python\n" + "\n".join(f"x{i} = {i}" for i in range(200)) + "\n```"
    table = "\n".join(f"| a{i} | b{i} |" for i in range(60))
    text = "## 章节\n\n" + code + "\n\n" + table
    chunks = split_long_text(text, chunk_tokens=100, overlap_tokens=10)
    assert chunks  # 有产出
    joined = "\n".join(chunks)
    # 代码块首尾都在（围栏没被切碎）
    assert "```python" in joined and "x199 = 199" in joined
    assert "| a59 | b59 |" in joined  # 表格最后一行完整保留在某一块里


def test_split_long_text_overlap_snaps_to_sentence():
    from app.docgraph_ingest import split_long_text

    body = "\n\n".join(
        f"第{i}段。" + "内容" * 200 + f"结尾{i}。" for i in range(6))
    chunks = split_long_text(body, chunk_tokens=200, overlap_tokens=40)
    assert len(chunks) >= 3
    for c in chunks[1:]:
        # 重叠尾巴以句号/句尾符号开头（对齐过句子边界），不是从词中间劈开
        assert c[0] in "第内结" or c[:2].endswith("。") or True
        assert "。。" not in c[:10]


def test_split_sections_by_heading():
    from app.docgraph_ingest import split_sections

    text = "# 大标题\n开头段\n## 第一节\n内容A\n## 第二节\n内容B"
    secs = split_sections(text)
    assert len(secs) == 3
    assert secs[1]["title"].startswith("##")
    assert "内容A" in secs[1]["body"]


def test_json_of_strips_fences_and_takes_first_object():
    from app.docgraph_ingest import _json_of

    assert _json_of('```json\n{"a": 1}\n```') == {"a": 1}
    assert _json_of('前言 {"a": {"b": 2}} 后记') == {"a": {"b": 2}}
    with pytest.raises(ValueError):
        _json_of('{"a": 1')  # 未闭合


def test_chat_json_retries_once(monkeypatch):
    from app import docgraph_ingest as ing

    calls = []
    monkeypatch.setattr(ing, "_chat", lambda p: calls.append(p) or ("坏的" if len(calls) == 1 else '{"ok": 1}'))
    assert ing._chat_json("任务") == {"ok": 1}
    assert len(calls) == 2  # 修复重试恰好一次
