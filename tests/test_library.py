"""资料库（文件夹树）测试：搬自老项目 folder_tree.py 的保护逻辑必须原样工作。

覆盖：双根目录幂等、同层重名、深度上限、防环移动、删除上移/级联不删条目、
条目 CRUD 与搜索、tree_text、统一入口 library_manage 的 action 分发。
"""
from __future__ import annotations

import json

import pytest

from app import library


@pytest.fixture(autouse=True)
def _clean_library():
    """每个测试前清空两张表，测试之间互不污染（走 conftest 的临时库）。"""
    from app import db

    db.init_db()  # library 测试不走 API，建表自己触发
    with db.connect() as conn:
        conn.execute("DELETE FROM library_folders")
        conn.execute("DELETE FROM library_entries")
    library._stamp_cache = None
    library._text_cache = ""
    yield


def _j(s: str) -> dict:
    return json.loads(s)


def test_roots_ensure_idempotent():
    assert library.ensure_roots() is True
    assert library.ensure_roots() is False
    t = library.tree()
    names = [f["name"] for f in t["folders"]]
    assert "笔记" in names and "文档" in names


def test_create_and_depth_limit():
    r = library.create_folder("文献", "", "催化降解相关")
    assert r["status"] == "ok"
    gid = r["id"]
    # 同层重名
    assert "已存在" in library.create_folder("文献")["error"]
    # 同层重名只限同一父下
    r2 = library.create_folder("子", gid)
    assert r2["status"] == "ok"
    # 深度上限：从「文献」往下连建到超限
    cur = gid
    for i in range(library.MAX_DEPTH + 1):
        r = library.create_folder(f"L{i}", cur)
        if i >= library.MAX_DEPTH:
            assert "层级不能超过" in r["error"]
        else:
            assert r["status"] == "ok"
            cur = r["id"]


def test_move_protection_and_path_recompute():
    a = library.create_folder("A")["id"]
    b = library.create_folder("B", a)["id"]
    c = library.create_folder("C", b)["id"]
    # 不能移到自己或后代下
    assert "不能把分组移动" in library.move_group(a, b)["error"]
    assert "不能把分组移动" in library.move_group(a, c)["error"]
    library.move_group(c, "")
    t = library.tree()
    cmap = {f["id"]: f for f in t["folders"]}
    assert cmap[c]["depth"] == 0 and cmap[c]["path"] == "C"


def test_delete_move_up_and_cascade():
    a = library.create_folder("A")["id"]
    b = library.create_folder("B", a)["id"]
    e = library.create_entry("条目", "内容", b)["id"]
    # 系统根不能删
    assert "不能删除" in library.delete_group(library.ROOT_NOTE)["error"]
    # cascade：子树删除，条目移到根（永不删条目）
    r = library.delete_group(a, mode="cascade")
    assert r["status"] == "ok"
    assert library.read_entry(e)["folder_id"] == ""
    # move_up：子分组整体上移；直接挂在被删分组里的条目上移到父级
    a = library.create_folder("A2")["id"]
    b = library.create_folder("B2", a)["id"]
    e2 = library.create_entry("条目2", "", b)["id"]
    e3 = library.create_entry("直挂条目", "", a)["id"]  # 直接在 A2 里
    library.delete_group(a, mode="move_up")
    # B2 连同其内容上移到根级（还在）
    assert library.read_entry(e2)["folder_id"] == b
    # 直接挂在 A2 的条目上移到根
    assert library.read_entry(e3)["folder_id"] == ""


def test_entry_crud_and_search():
    fid = library.create_folder("文献")["id"]
    eid = library.create_entry("Fenton 综述", "Fe3O4 在 pH=3 时降解 30 分钟去除 95% 罗丹明 B", fid)["id"]
    r = library.read_entry(eid)
    assert "罗丹明" in r["content"]
    s = library.search("罗丹明")
    assert s["count"] == 1 and "pH=3" in s["results"][0]["snippet"]
    library.update_entry(eid, content="更新后的正文")
    assert "更新后" in library.read_entry(eid)["content"]
    assert "不存在" in library.read_entry("ent-none")["error"]
    assert "query 不能为空" in library.search("")["error"]


def test_prompt_section_gated_by_entries():
    # 空库不注入，别让模型去查一个空入口（与 graph.prompt_section 同策略）
    assert library.prompt_section() == ""
    library.create_entry("笔记1", "内容")
    section = library.prompt_section()
    assert "共享资料库" in section and "library_search" in section
    assert "根级散条(1)" in section  # 未归组条目在树文本里可见


def test_manage_tool_dispatch():
    gid = _j(library.library_manage.invoke({"action": "create_folder", "name": "实验记录"}))
    assert gid["status"] == "ok"
    eid = _j(library.library_manage.invoke({
        "action": "create_entry", "title": "今天测了 pH", "content": "pH=5", "folder_id": gid["id"],
    }))
    assert eid["status"] == "ok"
    moved = _j(library.library_manage.invoke({
        "action": "move_entry", "entry_id": eid["id"], "new_parent_id": library.ROOT_DOC,
    }))
    assert moved["status"] == "ok"
    assert library.read_entry(eid["id"])["folder_id"] == library.ROOT_DOC
    # move_folder 防环也走统一入口
    child = _j(library.library_manage.invoke({
        "action": "create_folder", "name": "子夹", "folder_id": gid["id"],
    }))
    assert "不能把分组移动" in _j(library.library_manage.invoke({
        "action": "move_folder", "entry_id": gid["id"], "new_parent_id": child["id"],
    }))["error"]
    assert "未知 action" in _j(library.library_manage.invoke({"action": "nope"}))["error"]
