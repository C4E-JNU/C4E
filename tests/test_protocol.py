"""协议翻译器单测：直接构造 LangGraph 的 (chunk, meta) 事件流。

不依赖任何模型、不依赖 API key——因为要测的是"事件→SSE 帧"这段纯函数，
模型是上游的事。这样测试更快、更稳，也更贴近单测的本质。
"""
import json

from langchain_core.messages import AIMessageChunk, ToolMessage

from api.stream_protocol import translate


def _raw_tool_then_text():
    """模拟真实 DeepSeek 的事件序列：增量工具参数 → 工具结果 → 逐块文本。"""
    call_id = "call_test_1"
    # 模型流式吐出工具调用：name/id 在首片，args 分两片累积
    yield (
        AIMessageChunk(
            content="",
            tool_call_chunks=[{"name": "calculator", "args": "", "id": call_id, "index": 0}],
        ),
        {"langgraph_node": "model"},
    )
    yield (
        AIMessageChunk(
            content="",
            tool_call_chunks=[{"args": '{"expression": "123*456"}', "index": 0}],
        ),
        {"langgraph_node": "model"},
    )
    # tools 节点产出结果，工具参数此时已完整
    yield (ToolMessage(content="56088", tool_call_id=call_id), {"langgraph_node": "tools"})
    # 最终答案分两块输出
    yield (AIMessageChunk(content="123 乘以 456 等于 "), {"langgraph_node": "model"})
    yield (AIMessageChunk(content="56088。"), {"langgraph_node": "model"})


def _frames(raw=None) -> list[dict]:
    out = []
    for sse in translate(raw or _raw_tool_then_text()):
        if sse.strip() == "data: [DONE]":
            out.append({"type": "[DONE]"})
        else:
            out.append(json.loads(sse[len("data: ") :].strip()))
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


def test_tool_args_accumulated_from_chunks():
    """核心回归：参数分散在多片 chunk 里，必须累积成完整 JSON。"""
    frame = next(f for f in _frames() if f["type"] == "tool-input-available")
    assert frame["input"] == {"expression": "123*456"}


def test_tool_output_is_real_result():
    out = next(f for f in _frames() if f["type"] == "tool-output-available")
    assert "56088" in str(out["output"])


def test_text_streamed_in_chunks():
    deltas = [f["delta"] for f in _frames() if f["type"] == "text-delta"]
    assert len(deltas) > 1
    assert "56088" in "".join(deltas)


def test_frame_structure_is_sse():
    for sse in translate(_raw_tool_then_text()):
        assert sse.startswith("data: ")
        assert sse.endswith("\n\n")
        if sse.strip() != "data: [DONE]":
            json.loads(sse[len("data: ") :].strip())


def test_tool_frame_comes_before_text():
    """工具轨迹必须先于答案文本，前端才能按顺序渲染卡片。"""
    types = [f["type"] for f in _frames()]
    assert types.index("tool-output-available") < types.index("text-delta")
