"""FastAPI 集成测试：进程内起服务，验证流式端点与多轮。用 mock 保证离线可跑。"""
import json
import os
import threading
import time

os.environ["FW2_MODEL"] = "mock:test"

import httpx
import uvicorn


PORT = 8899
_server: uvicorn.Server | None = None
_base = f"http://127.0.0.1:{PORT}"


def _start():
    global _server
    cfg = uvicorn.Config("api.main:app", host="127.0.0.1", port=PORT, log_level="error")
    _server = uvicorn.Server(cfg)
    threading.Thread(target=_server.run, daemon=True).start()
    for _ in range(50):
        try:
            httpx.get(_base + "/api/health", timeout=0.3)
            return
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("服务未能启动")


_start()


def _chat(session: str, text: str) -> list[dict]:
    body = {"id": session, "messages": [{"role": "user", "parts": [{"type": "text", "text": text}]}]}
    frames = []
    with httpx.stream("POST", _base + "/api/chat", json=body, timeout=30) as r:
        assert r.headers.get("x-vercel-ai-ui-message-stream") == "v1"
        for line in r.iter_lines():
            if not line.startswith("data: "):
                continue
            payload = line[6:]
            if payload == "[DONE]":
                frames.append({"type": "[DONE]"})
                break
            frames.append(json.loads(payload))
    return frames


def test_health_and_status():
    assert httpx.get(_base + "/api/health").json()["ok"] is True
    st = httpx.get(_base + "/api/status").json()
    assert st["offline"] is True
    assert len(st["tools"]) == 6


def test_chat_stream_has_tool_trace():
    frames = _chat("test-api-1", "算 123*456")
    types = [f["type"] for f in frames]
    assert "tool-input-available" in types
    assert "tool-output-available" in types
    assert "text-delta" in types
    assert frames[-1]["type"] == "[DONE]"


def test_multi_turn_via_checkpointer():
    _chat("test-api-2", "算 123*456")
    frames = _chat("test-api-2", "再算一次")
    assert any(f["type"] == "text-delta" for f in frames)
    assert frames[-1]["type"] == "[DONE]"


def test_sessions_recorded():
    _chat("test-api-3", "你好")
    sessions = httpx.get(_base + "/api/sessions").json()["sessions"]
    assert any(s["id"] == "test-api-3" for s in sessions)
