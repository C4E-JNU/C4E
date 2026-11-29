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
    assert len(st["tools"]) == 6
    assert "ready" in st  # 取代旧的 offline：现在只报告 key 是否就绪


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


def test_recorder_rebuilds_parts(monkeypatch, tmp_path):
    """同一帧流既推前端也落库：文本/工具调用要按到达顺序还原。"""
    from app import db
    from app.config import settings
    from api.recorder import TurnRecorder

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "rec.sqlite"))
    db.init_db()
    sid = db.create_session(title="[test] 录音")["id"]

    rec = TurnRecorder(sid, "算 1+1")
    rec.feed('data: {"type":"text-delta","id":"t1","delta":"先算"}\n\n')
    rec.feed(
        'data: {"type":"tool-input-available","toolCallId":"c1",'
        '"toolName":"calculator","input":{"expression":"1+1"}}\n\n'
    )
    rec.feed('data: {"type":"tool-output-available","toolCallId":"c1","output":2}\n\n')
    rec.feed('data: {"type":"text-delta","id":"t2","delta":"等于 2"}\n\n')
    rec.commit()

    msgs = db.list_messages(sid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    parts = msgs[1]["parts"]
    assert parts[0] == {"type": "text", "text": "先算"}
    assert parts[1]["type"] == "tool-calculator"
    assert parts[1]["input"] == {"expression": "1+1"}
    assert parts[1]["output"] == 2
    assert parts[2] == {"type": "text", "text": "等于 2"}
