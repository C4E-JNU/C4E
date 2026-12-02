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
    # 模型是界面上可切换的运行时设置（用户切到过 v4.1-flash），断言格式而不是某个型号，
    # 否则只要用户换一次模型，这条测试就红——那是测试耦合了环境，不是产品 bug
    assert st["model"].startswith("deepseek:")
    # 11 个原有内置工具 + task（子智能体）+ P0 批次 5 个
    # （files_glob / todo_write / job_list / job_output / job_kill）+ P1 批次 3 个
    # （load_skill / enter_plan_mode / exit_plan_mode）+ read_image = 21
    # + 知识图谱 5 个（graph_schema / search / node / neighbors / query）= 26；
    # + 资料库 4 个（library_tree / search / read / manage）+ XWiki 2 个 = 32；
    # + 图谱库 5 个（dgraph_save / search / read / neighbors / manage）= 37；
    # + 浏览器控制 / 电脑操控（对齐主流 computer use）= 39；
    # MCP 工具在测试进程里通常没配，不计数
    names = set(st["tools"])
    assert len(st["tools"]) == 39 and "task" in names
    assert "browser" in names and "computer" in names
    assert {"dgraph_save", "dgraph_search", "dgraph_read", "dgraph_neighbors",
            "dgraph_manage"} <= names
    assert {"files_glob", "todo_write", "job_list", "job_output", "job_kill"} <= names
    assert {"load_skill", "enter_plan_mode", "exit_plan_mode", "read_image"} <= names
    assert {"graph_schema", "graph_search", "graph_node", "graph_neighbors", "graph_query"} <= names
    assert {"library_tree", "library_search", "library_read", "library_manage",
            "wiki_read", "wiki_write"} <= names
    assert "ready" in st  # 取代旧的 offline：现在只报告 key 是否就绪
    # 数据自洽：任何"分组存在但 workspace 对不上"的会话都是 bug
    assert st["integrity"] == []


def test_tool_specs_declare_render_intent():
    """工具只声明 6 类渲染意图，前端按意图分发，不按工具名分发。"""
    data = client.get("/api/tools").json()["tools"]
    intents = {t["intent"] for t in data}
    assert intents <= {"generic", "terminal", "diff", "search", "read", "web", "agent", "mcp", "todo"}
    by_name_agent = {t["name"]: t for t in data}
    assert by_name_agent["task"]["intent"] == "agent"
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


def test_settings_schema_and_clamp(monkeypatch, tmp_path):
    """设置页由 schema 驱动：键集合一致，越界/非法值被钳制而不是写坏内核。"""
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "params.sqlite"))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    db.init_db()

    d = client.get("/api/settings/schema").json()
    keys = {i["key"] for i in d["schema"]}
    assert {"mem.global", "mem.maxChars", "ctx.budget", "ctx.strategy", "ctx.compactAt", "ctx.spill"} <= keys
    assert keys == set(d["values"])

    # 三项界外值：数字钳制到 0.95、非法枚举退回默认、布尔按语义转
    saved = client.put(
        "/api/settings",
        json={"settings": {"ctx.compactAt": 5, "ctx.strategy": "nope", "ctx.spill": "false"}},
    ).json()["values"]
    assert saved["ctx.compactAt"] == 0.95
    assert saved["ctx.strategy"] == "summary"
    assert saved["ctx.spill"] is False


def test_ui_only_settings_persist(monkeypatch, tmp_path):
    """
    纯界面偏好也要落到服务端（2026-12-01 左侧栏钉选）。

    这类键不在运行时参数 SCHEMA 里——它们不影响内核，只影响界面。但"换台机器
    左侧栏就变回默认"是很烦的，所以走 db.save_settings 原样保存；同时不能污染
    values()：那不是内核参数，混进去会让 /api/settings/schema 的自洽断言失败。
    """
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "ui.sqlite"))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    db.init_db()

    pinned = ["memory", "subagents", "mcp"]
    client.put("/api/settings", json={"settings": {"navPinned": pinned}})
    got = client.get("/api/settings").json()
    assert got["settings"]["navPinned"] == pinned
    assert "navPinned" not in got["values"]

    # 清空也是一个合法值：左侧栏只剩新建任务与搜索
    client.put("/api/settings", json={"settings": {"navPinned": []}})
    assert client.get("/api/settings").json()["settings"]["navPinned"] == []


def test_three_layer_memory_injection(monkeypatch, tmp_path):
    """全局/组内/会话三层都能写、能读、能注入，关掉某一层就不再出现。"""
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "mem.sqlite"))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "workspace", str(tmp_path / "ws"))
    db.init_db()

    g = client.post("/api/groups", json={"name": "记忆组"}).json()
    s = client.post("/api/sessions", json={"groupId": g["id"], "title": "记忆会话"}).json()

    assert client.put("/api/memory", json={"scope": "global", "ref": "", "text": "回复用中文"}).json()["ok"]
    assert client.put("/api/memory", json={"scope": "group", "ref": g["id"], "text": "结论：A 方案更好"}).json()["ok"]
    assert client.put("/api/memory", json={"scope": "session", "ref": s["id"], "text": "下一步跑对照实验"}).json()["ok"]

    # 组内记忆落在分组目录里：跟着项目走，不是藏在库里
    memo = tmp_path / "ws" / "记忆组" / ".c4e" / "MEMORY.md"
    assert memo.read_text(encoding="utf-8").strip() == "结论：A 方案更好"

    d = client.get("/api/memory", params={"sessionId": s["id"]}).json()
    assert [layer["chars"] > 0 for layer in d["layers"]] == [True, True, True]
    assert "回复用中文" in d["effective"]["text"]
    assert "结论：A 方案更好" in d["effective"]["text"]
    assert "下一步跑对照实验" in d["effective"]["text"]
    assert d["effective"]["tokens"] > 0

    # 关掉组内注入：只影响注入，不删文件
    client.put("/api/settings", json={"settings": {"mem.group": False}})
    off = client.get("/api/memory", params={"sessionId": s["id"]}).json()
    assert "结论：A 方案更好" not in off["effective"]["text"]
    assert memo.exists()

    # 删掉这一层：文件内容清空，注入块也不再有
    assert client.delete("/api/memory", params={"scope": "group", "ref": g["id"]}).json()["ok"]
    assert memo.read_text(encoding="utf-8") == ""


def test_memory_truncation_keeps_tail(monkeypatch, tmp_path):
    """单层超过上限只保留尾部：记忆是追加写的，最近的更重要。"""
    from app import db, memory
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "cut.sqlite"))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    db.init_db()
    db.save_settings({"mem.maxChars": 500})

    body = "旧内容" * 300 + "最新的结论"
    layer = memory.write("global", "", body)
    assert layer["chars"] > 500
    assert layer["truncated"] is True
    assert layer["injected"].startswith("…（前")
    assert layer["injected"].endswith("最新的结论")


def test_digest_writes_group_progress_and_respects_switch(monkeypatch, tmp_path):
    """每轮结束往组内记忆追加一行；关掉开关就不写。"""
    from app import db, memory
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "digest.sqlite"))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    db.init_db()
    group = {"id": "g1", "name": "进度组", "path": str(tmp_path / "proj")}

    line = memory.digest_turn(group, "画一张趋势图", [{"path": "out/trend.png"}], "ok")
    assert line and "画一张趋势图" in line and "trend.png" in line
    text = (tmp_path / "proj" / ".c4e" / "MEMORY.md").read_text(encoding="utf-8")
    assert text.startswith("# 组内记忆") and "trend.png" in text

    db.save_settings({"mem.autoGroup": False})
    assert memory.digest_turn(group, "不该被记下来", [], "ok") is None
    assert "不该被记下来" not in (tmp_path / "proj" / ".c4e" / "MEMORY.md").read_text(encoding="utf-8")


def test_context_params_control_trigger_and_spill(monkeypatch, tmp_path):
    """预算/触发比/落盘阈值/首尾行数都真的生效，不生效的开关就是假开关。"""
    from app import context, db
    from app.config import settings
    from app.paths import reset_cwd, set_cwd

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "ctx.sqlite"))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    db.init_db()
    db.save_settings({"ctx.budget": 20000, "ctx.compactAt": 0.5})
    assert context.budget() == 20000
    assert context.trigger_tokens() == 10000

    token = set_cwd(tmp_path)
    try:
        big = "\n".join(f"row {i}" for i in range(2000))
        db.save_settings({"ctx.spillTokens": 200, "ctx.spillHead": 4, "ctx.spillTail": 0})
        out = context.spill("custom", big)
        assert "已落盘" in out
        assert out.count("\n") < 12  # 只回传 4 行首部，没有尾部

        db.save_settings({"ctx.spill": False})
        off = context.spill("custom", big)
        assert "落盘已关闭" in off and "已落盘" not in off
    finally:
        reset_cwd(token)


# ---------------- 权限 / 审批 / 搜索 ----------------

def _fresh(monkeypatch, tmp_path, name):
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / f"{name}.sqlite"))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "workspace", str(tmp_path / "ws"))
    db.init_db()
    return db


def test_permission_modes_are_real_boundaries(monkeypatch, tmp_path):
    """只读是硬边界；工作区写入限制绝对路径；完全访问才放开。"""
    from app import permissions

    _fresh(monkeypatch, tmp_path, "perm")
    sid = client.post("/api/sessions", json={"title": "权限"}).json()["id"]

    # 默认 workspace-write + ask：写相对路径放行，命令要问
    assert permissions.evaluate(sid, "files_write", {"path": "a.md"})[0] == "allow"
    assert permissions.evaluate(sid, "shell_run", {"command": "echo hi"})[0] == "ask"
    assert permissions.evaluate(sid, "files_write", {"path": "C:/Windows/x.txt"})[0] == "deny"

    # 只读：写与执行都直接拒绝，不给"问一下"的机会
    permissions.set_policy(sid, mode="read-only")
    assert permissions.evaluate(sid, "files_write", {"path": "a.md"})[0] == "deny"
    assert permissions.evaluate(sid, "shell_run", {"command": "echo hi"})[0] == "deny"
    assert permissions.evaluate(sid, "files_read", {"path": "a.md"})[0] == "allow"

    # 完全访问 + never：不设边界，也不再问；ask 会被策略直接拒
    permissions.set_policy(sid, mode="danger-full-access", approval="never")
    assert permissions.evaluate(sid, "shell_run", {"command": "echo hi"})[0] == "deny"
    assert "从不询问" in permissions.evaluate(sid, "shell_run", {"command": "echo hi"})[1]


def test_allowlist_skips_ask_but_not_read_only(monkeypatch, tmp_path):
    """白名单只跳过询问，不能突破只读——否则只读是假的。"""
    from app import permissions

    _fresh(monkeypatch, tmp_path, "allow")
    sid = client.post("/api/sessions", json={"title": "白名单"}).json()["id"]
    permissions.set_policy(sid, mode="workspace-write", allow_tools=["shell_run"])
    assert permissions.evaluate(sid, "shell_run", {"command": "echo hi"})[0] == "allow"

    permissions.set_policy(sid, mode="read-only")
    assert permissions.evaluate(sid, "shell_run", {"command": "echo hi"})[0] == "deny"


def test_approval_roundtrip_grants_session(monkeypatch, tmp_path):
    """审批：请求 → 队列可见 → 允许本会话 → 结果回传 + 白名单落库 + 审计两条。"""
    import threading
    import time

    from app import events, permissions

    _fresh(monkeypatch, tmp_path, "appr")
    sid = client.post("/api/sessions", json={"title": "审批"}).json()["id"]
    permissions.set_policy(sid, mode="danger-full-access", approval="ask")

    box: dict[str, str] = {}

    def worker():
        box["outcome"] = permissions.request_approval(sid, "shell_run", {"command": "echo hi"}, "测试", "call-1")

    t = threading.Thread(target=worker)
    t.start()

    item = None
    for _ in range(50):
        pending = permissions.pending(sid)
        if pending:
            item = pending[0]
            break
        time.sleep(0.05)
    assert item and item["tool"] == "shell_run" and item["args"]["command"] == "echo hi"

    assert client.post(f"/api/approvals/{item['id']}", json={"decision": "allow-session"}).json()["ok"]
    t.join(5)
    assert box["outcome"] == "allowed-once"

    policy = permissions.policy_of(sid)
    assert "shell_run" in policy["allowTools"]
    kinds = [e["type"] for e in permissions.audit(sid)]
    assert "approval/asked" in kinds and "approval/decided" in kinds
    assert client.get("/api/approvals", params={"sessionId": sid}).json()["pending"] == []


def test_permission_api_persists_per_session(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path, "permapi")
    sid = client.post("/api/sessions", json={"title": "接口"}).json()["id"]

    before = client.get("/api/permissions", params={"sessionId": sid}).json()
    assert before["mode"] == "workspace-write" and len(before["presets"]) == 3

    after = client.put(
        "/api/permissions",
        json={"sessionId": sid, "mode": "read-only", "approval": "ask"},
    ).json()
    assert after["mode"] == "read-only" and after["preset"] == "read-only"

    again = client.get("/api/permissions", params={"sessionId": sid}).json()
    assert again["mode"] == "read-only"
    assert client.put("/api/permissions", json={"sessionId": sid, "mode": "nope"}).status_code == 400


def test_search_covers_messages_and_files(monkeypatch, tmp_path):
    """搜索必须命中消息正文与文件内容，而不是只过滤标题。"""
    from app import events, search

    db = _fresh(monkeypatch, tmp_path, "search")
    folder = tmp_path / "ws" / "搜索组"
    folder.mkdir(parents=True)
    group = client.post("/api/groups", json={"name": "搜索组", "path": str(folder)}).json()
    sid = client.post("/api/sessions", json={"groupId": group["id"], "title": "搜索会话"}).json()["id"]
    events.begin_turn(sid, "帮我找一下时空裂隙的资料")
    events.append(sid, "t1", "part/text", {"text": "时空裂隙是一种假设结构"})
    (folder / "notes.md").write_text("这里也提到时空裂隙\n第二行", encoding="utf-8")

    d = search.search("时空裂隙", group_id=group["id"])
    kinds = {g["type"]: g["items"] for g in d["groups"]}
    assert kinds["message"][0]["sessionId"] == sid
    assert any(i["path"] == "notes.md" for i in kinds["file"])
    assert any(s["type"] == "message" and s["count"] > 0 for s in d["sources"])
    assert client.get("/api/search", params={"q": "时空裂隙", "groupId": group["id"]}).json()["total"] >= 2


def test_web_search_returns_sources_and_truncates(monkeypatch):
    """搜索结果是"来源清单"：有条数上限，且每条都有可点的 URL。"""
    from app import web

    monkeypatch.setattr(
        web,
        "_search_bing",
        lambda q, n: [
            {"title": f"结果{i}", "url": f"https://example.com/{i}", "snippet": "摘要", "provider": "bing"}
            for i in range(5)
        ],
    )
    d = web.search("任意", 3)
    assert d["count"] == 3 and d["truncated"] is True
    assert all(s["url"].startswith("https://") for s in d["sources"])
    text = web.format_search(d)
    assert "https://example.com/0" in text and "不要编造来源" in text


def test_fetch_blocks_private_addresses(monkeypatch, tmp_path):
    """SSRF 防线：本机/内网地址在发起请求前就被拒绝。"""
    from app import web

    _fresh(monkeypatch, tmp_path, "ssrf")
    for bad in ("http://127.0.0.1:8000/", "http://localhost/admin", "file:///etc/passwd"):
        try:
            web.fetch(bad)
        except web.WebError as exc:
            assert exc.code in ("WEB_BLOCKED_URL", "WEB_INVALID_URL")
        else:
            raise AssertionError(f"应当拒绝 {bad}")


def test_shell_denylist_and_output(monkeypatch, tmp_path):
    from app import shell, tools
    from app.paths import reset_cwd, set_cwd

    _fresh(monkeypatch, tmp_path, "shell")
    token = set_cwd(tmp_path)
    try:
        denied = shell.run("rm -rf /")
        assert denied["ok"] is False and denied["code"] == "COMMAND_DENIED"

        ok = shell.run("echo fw2-shell")
        assert ok["ok"] is True and "fw2-shell" in str(ok["output"])

        # read-before-edit：没读就改，直接拒绝（避免凭想象覆盖文件）
        (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
        blocked = tools.files_edit.invoke({"path": "a.txt", "old": "hello", "new": "hi"})
        assert "files_read" in blocked
        tools.files_read.invoke({"path": "a.txt"})
        done = tools.files_edit.invoke({"path": "a.txt", "old": "hello", "new": "hi"})
        assert "已修改" in done and (tmp_path / "a.txt").read_text(encoding="utf-8") == "hi"

        # 读取侧保护：密钥文件不允许进上下文
        (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=sk-secret", encoding="utf-8")
        guarded = tools.files_read.invoke({"path": ".env"})
        assert "拒绝读取" in guarded and "sk-secret" not in guarded
    finally:
        reset_cwd(token)


def test_library_folder_api_and_upload(monkeypatch, tmp_path):
    """分组 CRUD 端点 + 文件上传建条目（老项目树 UI 的后端面）。"""
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "lib.sqlite"))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    db.init_db()

    gid = client.post("/api/library/folder", json={"name": "组会", "intro": "每周汇报"}).json()
    assert gid["status"] == "ok"
    # 改名走 PATCH
    r = client.patch("/api/library/folder", json={"id": gid["id"], "name": "组会记录", "intro": "每周组会"}).json()
    assert r["status"] == "ok"
    assert any(f["name"] == "组会记录" for f in client.get("/api/library").json()["folders"])
    # 上传 .txt → 建条目并进该分组
    resp = client.post("/api/library/upload?folderId=" + gid["id"],
                       files={"file": ("LAMMPS笔记.txt", "晶体弛豫完成后输出能量。".encode(), "text/plain")})
    assert resp.status_code == 200
    up = resp.json()
    assert up["status"] == "ok"
    entry = client.get("/api/library/entry", params={"id": up["id"]}).json()
    assert entry["folder_id"] == gid["id"] and "弛豫" in entry["content"]
    # 删分组（move_up）：条目上移不丢
    r = client.delete("/api/library/folder", params={"id": gid["id"]}).json()
    assert r["status"] == "ok"
    assert client.get("/api/library/entry", params={"id": up["id"]}).json()["folder_id"] == ""


def test_xwiki_password_masked_and_sentinel(monkeypatch, tmp_path):
    """XWiki 密码：GET 只回掩码不回明文；掩码原样回传 = 不改动（不盖掉真密码）。"""
    import json as _json

    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "xw.sqlite"))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    db.init_db()

    real = {"xwiki.baseUrl": "http://wiki.local", "xwiki.user": "u", "xwiki.password": "real-pass"}
    client.put("/api/settings", json={"settings": real})
    got = client.get("/api/settings").json()["settings"]
    assert got["xwiki.password"] == "••••••••"          # 明文不出网
    assert got["xwiki.baseUrl"] == "http://wiki.local"
    # 前端把掩码原样回传（用户没改密码）→ 真密码不被盖掉（settings 存的是 JSON 串）
    client.put("/api/settings", json={"settings": {"xwiki.password": "••••••••"}})
    with db.connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key='xwiki.password'").fetchone()
    assert row and _json.loads(row["value"]) == "real-pass"


def test_library_folder_api_and_upload(monkeypatch, tmp_path):
    """分组 CRUD 端点 + 文件上传建条目（老项目树 UI 的后端面）。"""
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "lib.sqlite"))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    db.init_db()

    gid = client.post("/api/library/folder", json={"name": "组会", "intro": "每周汇报"}).json()
    assert gid["status"] == "ok"
    # 改名走 PATCH
    r = client.patch("/api/library/folder", json={"id": gid["id"], "name": "组会记录", "intro": "每周组会"}).json()
    assert r["status"] == "ok"
    assert any(f["name"] == "组会记录" for f in client.get("/api/library").json()["folders"])
    # 上传 .txt → 建条目并进该分组
    resp = client.post("/api/library/upload?folderId=" + gid["id"],
                       files={"file": ("LAMMPS笔记.txt", "晶体弛豫完成后输出能量。".encode(), "text/plain")})
    assert resp.status_code == 200
    up = resp.json()
    assert up["status"] == "ok"
    entry = client.get("/api/library/entry", params={"id": up["id"]}).json()
    assert entry["folder_id"] == gid["id"] and "弛豫" in entry["content"]
    # 删分组（move_up）：条目上移不丢
    r = client.delete("/api/library/folder", params={"id": gid["id"]}).json()
    assert r["status"] == "ok"
    assert client.get("/api/library/entry", params={"id": up["id"]}).json()["folder_id"] == ""
