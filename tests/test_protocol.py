"""协议翻译器测试：不依赖 API key，用 mock 验证完整 SSE 帧序列。"""
import json
import os

os.environ.setdefault("FW2_MODEL", "mock:test")

from langchain.agents import create_agent
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from app.mock_model import ToolCallingMock
from api.stream_protocol import translate


@tool
def calculator(expression: str) -> str:
    """计算表达式。"""
    return "56088"


def _frames() -> list[dict]:
    agent = create_agent(model=ToolCallingMock(), tools=[calculator], checkpointer=InMemorySaver())
    raw = agent.stream(
        {"messages": [{"role": "user", "content": "算 123*456"}]},
        config={"configurable": {"thread_id": "test-protocol"}},
        stream_mode="messages",
    )
    out = []
    for sse in translate(raw):
        if sse.strip() == "data: [DONE]":
            out.append({"type": "[DONE]"})
        else:
            payload = sse[len("data: "):].strip()
            out.append(json.loads(payload))
    return out


def test_frames_have_start_and_finish():
    frames = _frames()
    assert frames[0]["type"] == "start"
    assert frames[-2]["type"] == "finish"
    assert frames[-1]["type"] == "[DONE]"


def test_tool_call_frames_present():
    types = [f["type"] for f in _frames()]
    assert "tool-input-start" in types
    assert "tool-input-available" in types
    assert "tool-output-available" in types


def test_tool_output_is_real_result():
    frames = _frames()
    out = next(f for f in frames if f["type"] == "tool-output-available")
    assert "56088" in str(out["output"])


def test_text_streamed_in_chunks():
    deltas = [f["delta"] for f in _frames() if f["type"] == "text-delta"]
    assert len(deltas) > 1, "mock 应逐块输出文本"
    assert "56088" in "".join(deltas)


def test_frame_structure_is_sse():
    """每条帧必须是 data: {json}\\n\\n 格式。"""
    agent = create_agent(model=ToolCallingMock(), tools=[calculator], checkpointer=InMemorySaver())
    raw = agent.stream(
        {"messages": [{"role": "user", "content": "hi"}]},
        config={"configurable": {"thread_id": "test-sse"}},
        stream_mode="messages",
    )
    for sse in translate(raw):
        assert sse.startswith("data: ")
        assert sse.endswith("\n\n")
        if sse.strip() != "data: [DONE]":
            json.loads(sse[len("data: "):].strip())
