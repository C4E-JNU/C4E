"""FastAPI 集成测试：用 TestClient 进程内测试，不起真实端口。

只测不依赖模型的基础端点（健康/状态/CORS/会话）。
聊天流式链路依赖真实 API key，属于手动端到端验证范畴。
"""
from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def test_health_and_status():
    assert client.get("/api/health").json()["ok"] is True
    st = client.get("/api/status").json()
    assert st["model"] == "deepseek:deepseek-chat"
    assert len(st["tools"]) == 7
    assert "ready" in st  # 取代旧的 offline：现在只报告 key 是否就绪
    # 数据自洽：任何"分组存在但 workspace 对不上"的会话都是 bug
    assert st["integrity"] == []


def test_tool_specs_declare_render_intent():
    """工具只声明 6 类渲染意图，前端按意图分发，不按工具名分发。"""
    data = client.get("/api/tools").json()["tools"]
    intents = {t["intent"] for t in data}
    assert intents <= {"generic", "terminal", "diff", "search", "read", "web"}
    by_name = {t["name"]: t for t in data}
    assert by_name["code_run_python"]["intent"] == "terminal"
    assert by_name["search_grep"]["intent"] == "search"
    assert by_name["files_write"]["intent"] == "diff"
    assert by_name["present_file"]["label"]


def test_status_uses_cors_whitelist():
    """预检应回显白名单 origin，而不是 *. """
    r = client.options(
        "/api/chat",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_sessions_endpoint():
    r = client.get("/api/sessions")
    assert r.status_code == 200
    assert "sessions" in r.json()


def test_session_crud_lifecycle():
    """新建 → 改名/置顶 → 归档 → 恢复 → 删除，全部走真实接口。"""
    created = client.post("/api/sessions", json={"title": "[test] 任务"}).json()
    sid = created["id"]

    patched = client.patch(
        f"/api/sessions/{sid}", json={"title": "[test] 改名", "pinned": True}
    ).json()
    assert patched["title"] == "[test] 改名"
    assert patched["pinned"] is True

    active_ids = [s["id"] for s in client.get("/api/sessions").json()["sessions"]]
    assert sid in active_ids

    client.patch(f"/api/sessions/{sid}", json={"archived": True})
    active_ids = [s["id"] for s in client.get("/api/sessions").json()["sessions"]]
    archived_ids = [
        s["id"] for s in client.get("/api/sessions?archived=1").json()["sessions"]
    ]
    assert sid not in active_ids
    assert sid in archived_ids

    assert client.post(f"/api/sessions/{sid}/restore").status_code == 200
    assert client.delete(f"/api/sessions/{sid}").status_code == 200
    active_ids = [s["id"] for s in client.get("/api/sessions").json()["sessions"]]
    assert sid not in active_ids


def test_group_lifecycle(tmp_path, monkeypatch):
    """分组 = 项目文件夹：命名必填、目录自动创建、任务继承目录、移除后任务不丢。"""
    from pathlib import Path

    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "groups.sqlite"))
    monkeypatch.setattr(settings, "workspace", str(tmp_path / "ws"))
    db.init_db()

    # 空名必须被拒绝：新建任务要先命名分组
    assert client.post("/api/groups", json={"name": "  "}).status_code == 400

    g = client.post("/api/groups", json={"name": "论文实验"}).json()
    assert g["name"] == "论文实验"
    # 不选文件夹 → 默认工作区下建同名目录
    assert Path(g["path"]) == (tmp_path / "ws" / "论文实验").resolve()
    assert Path(g["path"]).is_dir()

    # 同一个文件夹不能挂两个分组
    assert client.post("/api/groups", json={"name": "重复"} | {"path": g["path"]}).status_code == 409

    # 任务必须落在分组里，workspace 跟着分组走（工具 cwd 的来源）
    s = client.post("/api/sessions", json={"groupId": g["id"], "title": "[test] 组内任务"}).json()
    assert s["groupId"] == g["id"]
    assert Path(s["workspace"]) == Path(g["path"])

    # 组内产物：按 root 取 recent，能看到刚写进去的文件
    (Path(g["path"]) / "result.md").write_text("# 结论", encoding="utf-8")
    recent = client.get("/api/files/recent", params={"root": g["path"]}).json()
    assert [f["name"] for f in recent["items"]] == ["result.md"]
    assert client.get("/api/files/tree", params={"root": g["path"]}).json()["items"][0]["name"] == "result.md"
    # 未注册的目录拒绝访问（root 不是授权凭证）
    assert "error" in client.get("/api/files/recent", params={"root": str(tmp_path)}).json()

    # 目录浏览：新建分组时可挑文件夹
    dirs = client.get("/api/fs/dirs", params={"path": str(tmp_path)}).json()
    assert any(d["name"] == "ws" for d in dirs["items"])

    # 任务可移到另一个分组，workspace（也就是工具 cwd）跟着换
    g2 = client.post("/api/groups", json={"name": "第二位"}).json()
    moved = client.patch(f"/api/sessions/{s['id']}", json={"groupId": g2["id"]}).json()
    assert moved["groupId"] == g2["id"]
    assert Path(moved["workspace"]) == Path(g2["path"])
    client.patch(f"/api/sessions/{s['id']}", json={"groupId": g["id"]})

    # 移出分组：任务退回未分组，但不会被删
    assert client.delete(f"/api/groups/{g['id']}").json()["movedTasks"] == 1
    again = client.get(f"/api/sessions/{s['id']}").json()
    assert again["groupId"] is None
    assert g["id"] not in [x["id"] for x in client.get("/api/groups").json()["groups"]]


def test_recorder_rebuilds_parts(monkeypatch, tmp_path):
    """同一帧流既推前端也落成事件：文本/工具调用要按到达顺序还原。"""
    from app import db, events
    from app.config import settings
    from api.recorder import TurnRecorder

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "rec.sqlite"))
    db.init_db()
    sid = db.create_session(title="[test] 录音")["id"]

    turn = events.begin_turn(sid, "算 1+1")
    rec = TurnRecorder(sid, turn["turnId"])
    rec.feed('data: {"type":"text-delta","id":"t1","delta":"先算"}\n\n')
    rec.feed(
        'data: {"type":"tool-input-available","toolCallId":"c1",'
        '"toolName":"calculator","input":{"expression":"1+1"}}\n\n'
    )
    rec.feed('data: {"type":"tool-output-available","toolCallId":"c1","output":2}\n\n')
    rec.feed('data: {"type":"text-delta","id":"t2","delta":"等于 2"}\n\n')
    rec.commit()

    msgs = events.derive_messages(sid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    parts = msgs[1]["parts"]
    assert parts[0] == {"type": "text", "text": "先算"}
    assert parts[1]["type"] == "tool-calculator"
    assert parts[1]["input"] == {"expression": "1+1"}
    assert parts[1]["output"] == 2
    assert parts[2] == {"type": "text", "text": "等于 2"}
    # 轮次结束后不再显示"运行中"
    assert db.is_running(sid) is False


def test_event_log_is_append_only_and_resumable(monkeypatch, tmp_path):
    """seq 单调 → 前端按 since 续传；同一份日志派生出的消息与顺序一致。"""
    from app import db, events
    from app.config import settings
    from api.recorder import TurnRecorder

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "ev.sqlite"))
    db.init_db()
    sid = db.create_session(title="[test] 续传")["id"]

    turn1 = events.begin_turn(sid, "第一问")
    r1 = TurnRecorder(sid, turn1["turnId"])
    r1.feed('data: {"type":"text-delta","id":"a","delta":"第一答"}\n\n')
    r1.commit()
    anchor = events.last_seq(sid)

    turn2 = events.begin_turn(sid, "第二问")
    r2 = TurnRecorder(sid, turn2["turnId"])
    r2.feed('data: {"type":"text-delta","id":"b","delta":"第二答"}\n\n')
    r2.commit()

    delta = client.get(f"/api/sessions/{sid}/events", params={"since": anchor}).json()
    assert delta["lastSeq"] > anchor
    types = [e["type"] for e in delta["events"]]
    assert types[0] == "turn/start"
    assert "turn/end" in types
    # 增量里只有第二轮，不会把第一轮重复推一遍
    assert all(e["payload"].get("text") != "第一问" for e in delta["events"])

    full = client.get(f"/api/sessions/{sid}/messages").json()
    assert [m["role"] for m in full["messages"]] == [
        "user", "assistant", "user", "assistant",
    ]
    assert full["lastSeq"] == delta["lastSeq"]
    assert full["running"] is False


def test_deliverables_merge_present_and_diff(monkeypatch, tmp_path):
    """产物双源：工具声明优先，轮次 diff 兜底，两者能区分来源。"""
    from app import db, events
    from app.config import settings
    from api.recorder import TurnRecorder

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "dl.sqlite"))
    db.init_db()
    sid = db.create_session(title="[test] 产物")["id"]

    turn = events.begin_turn(sid, "出个报告")
    rec = TurnRecorder(sid, turn["turnId"])
    rec.feed('data: {"type":"text-delta","id":"a","delta":"好了"}\n\n')
    rec.commit(
        presented=[{"path": "report.md", "title": "报告", "kind": "file"}],
        changed=[
            {"path": "report.md", "change": "add", "size": 12, "mtime": 1},
            {"path": "tmp/data.csv", "change": "add", "size": 30, "mtime": 1},
            {"path": "old.txt", "change": "delete", "size": 0, "mtime": 0},
        ],
    )

    items = client.get(f"/api/sessions/{sid}/deliverables").json()["items"]
    by_path = {i["path"]: i for i in items}
    assert by_path["report.md"]["source"] == "present"
    assert by_path["report.md"]["title"] == "报告"
    assert by_path["tmp/data.csv"]["source"] == "diff"
    # 删除的文件不算产物
    assert "old.txt" not in by_path

    ctx = client.get(f"/api/sessions/{sid}/context").json()
    assert ctx["messages"] == 2
    assert ctx["tokens"] > 0
    assert 0 < ctx["ratio"] < 1


def test_archive_blocked_while_running(monkeypatch, tmp_path):
    """正在跑的轮次不允许静默归档：要么等，要么显式 force。"""
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "run.sqlite"))
    db.init_db()
    sid = db.create_session(title="[test] 运行中")["id"]
    db.mark_running(sid, "t_running")

    blocked = client.patch(f"/api/sessions/{sid}", json={"archived": True})
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "running"

    forced = client.patch(f"/api/sessions/{sid}", json={"archived": True, "force": True})
    assert forced.status_code == 200
    db.clear_running(sid)


def test_membership_self_heals(monkeypatch, tmp_path):
    """group_id 与 workspace 双校验：对不上就以分组目录为准修正。"""
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "mem.sqlite"))
    db.init_db()
    g = db.create_group("分组A", str(tmp_path / "wsA"))
    sid = db.create_session(title="[test] 双校验", workspace=g["path"], group_id=g["id"])["id"]

    with db.connect() as conn:
        conn.execute(
            "UPDATE sessions SET workspace = ? WHERE id = ?", (str(tmp_path / "其他地方"), sid)
        )
    assert db.audit_membership(), "先制造不一致"

    assert db.repair_membership() >= 1
    assert db.audit_membership() == []
    assert db.get_session(sid)["workspace"] == g["path"]


def test_pin_is_global_ordered_set(monkeypatch, tmp_path):
    """置顶不是 bool：后置顶的排最前，取消置顶回到按时间排的序列。"""
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "pin.sqlite"))
    db.init_db()
    a = db.create_session(title="[test] A")["id"]
    b = db.create_session(title="[test] B")["id"]

    client.patch(f"/api/sessions/{a}", json={"pinned": True})
    client.patch(f"/api/sessions/{b}", json={"pinned": True})
    order = [s["id"] for s in client.get("/api/sessions").json()["sessions"]]
    # 后置顶的 B 在最前，说明是"有序集"而不是"布尔分组"
    assert order.index(b) < order.index(a)

    client.patch(f"/api/sessions/{b}", json={"pinned": False})
    order = [s["id"] for s in client.get("/api/sessions").json()["sessions"]]
    assert order.index(a) < order.index(b)


def test_spill_keeps_full_text_on_disk(monkeypatch, tmp_path):
    """大结果落盘：回给模型的是首尾替身，磁盘上是全文，快照不把 .spill 当产物。"""
    from app import context, snapshot
    from app.config import settings
    from app.paths import set_cwd, reset_cwd

    monkeypatch.setattr(settings, "workspace", str(tmp_path))
    token = set_cwd(tmp_path)
    try:
        big = "\n".join(f"row {i}" for i in range(4000))
        out = context.spill("big", big)
        assert len(out) < len(big) / 10
        assert "已落盘" in out
        spills = context.spill_files(tmp_path)
        assert spills and spills[0]["path"].startswith(".spill/")
        assert (tmp_path / spills[0]["path"]).read_text(encoding="utf-8") == big
        # 落盘文件不能污染产物（否则每轮产物里都会多出几份中间结果）
        assert not any(".spill" in p for p in snapshot.take(tmp_path))
    finally:
        reset_cwd(token)
