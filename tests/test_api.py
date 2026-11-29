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
