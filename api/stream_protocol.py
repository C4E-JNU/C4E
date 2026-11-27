"""LangGraph 事件 → AI SDK UI Message Stream v1 协议帧。

协议来自 AI SDK 官方文档（2026）：
- 每条帧是 SSE:  data: {json}\\n\\n
- 响应头必须带 x-vercel-ai-ui-message-stream: v1
- 帧类型：start / text-start / text-delta / text-end /
          tool-input-start / tool-input-available / tool-output-available /
          finish / [DONE]

为什么手写而不调 AI SDK：后端是 Python，AI SDK 只有 TS 版；官方文档明确
允许用 Python 自定义后端，只要产出兼容的 SSE 帧。这一层就是那个"接缝"。

工具参数的坑（实测 DeepSeek）：
- OpenAI/DeepSeek 的 tool_call 是流式的：第一个 chunk 带 name + id 但 args 为空，
  后续 chunk 只带 args 片段（name/id 都是 None）。
- LangChain 的 chunk.tool_calls 始终是不完整的空 args；完整参数要从
  chunk.tool_call_chunks 逐个累积。
- 因此策略：用 tool_call_chunks 累积参数，在 tools 节点产出 ToolMessage 时
  （此时参数已完整）一次性发 tool-input-available + tool-output-available。
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Iterator

from langchain_core.messages import AIMessageChunk, ToolMessage


def frame(payload: dict) -> str:
    """把 dict 编码成一条 SSE data 帧。"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _parse_args(raw: str):
    """把累积的 JSON 参数片段解析成 dict；解析不了就原样返回。"""
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return raw


def translate(langgraph_stream: Iterator[tuple], message_id: str | None = None) -> Iterator[str]:
    """核心翻译器：消费 agent.stream(stream_mode='messages') 的 (chunk, meta) 对，
    产出 AI SDK 能直接消费的 SSE 帧序列。
    """
    msg_id = message_id or f"msg_{uuid.uuid4().hex}"
    text_open = False
    text_id = f"text_{msg_id}"
    started = False
    # 工具参数累积：index → {name, id, args_raw}
    calls: dict[int, dict[str, Any]] = {}
    # 已发过 available 帧的 call_id（避免重复）
    completed: set[str] = set()

    def ensure_start():
        nonlocal started
        if not started:
            started = True
            return frame({"type": "start", "messageId": msg_id})
        return ""

    def ensure_text_start():
        nonlocal text_open
        if not text_open:
            text_open = True
            return frame({"type": "text-start", "id": text_id})
        return ""

    def close_text():
        nonlocal text_open
        if text_open:
            text_open = False
            return frame({"type": "text-end", "id": text_id})
        return ""

    for chunk, meta in langgraph_stream:
        # ---- 工具调用：从 tool_call_chunks 累积参数 ----
        if isinstance(chunk, AIMessageChunk):
            tccs = getattr(chunk, "tool_call_chunks", None) or []
            for tcc in tccs:
                if not isinstance(tcc, dict):
                    tcc = dict(tcc)
                idx = int(tcc.get("index", 0) or 0)
                slot = calls.setdefault(idx, {"name": "", "id": "", "raw": ""})
                if tcc.get("name"):
                    slot["name"] = tcc["name"]
                if tcc.get("id"):
                    slot["id"] = tcc["id"]
                slot["raw"] += tcc.get("args") or ""

            # Mock 模型直接给完整 tool_calls（无 chunks）——兼容处理
            if not tccs and getattr(chunk, "tool_calls", None):
                for i, tc in enumerate(chunk.tool_calls):
                    slot = calls.setdefault(i, {"name": "", "id": "", "raw": ""})
                    slot["name"] = tc.get("name") or slot["name"]
                    slot["id"] = tc.get("id") or slot["id"]
                    if tc.get("args"):
                        slot["args"] = tc["args"]

        # ---- 工具结果：此时参数已完整，发 available + output ----
        if isinstance(chunk, ToolMessage):
            call_id = chunk.tool_call_id
            # 找到对应的累积槽（按 id 匹配，兜底取第一个未完成的）
            slot = next((s for s in calls.values() if s.get("id") == call_id), None)
            if slot is None:
                slot = next((s for s in calls.values() if not s.get("_done")), None)
            if slot is not None and not slot.get("_done"):
                slot["_done"] = True
                cid = slot.get("id") or call_id
                name = slot.get("name") or "tool"
                args = slot.get("args") or _parse_args(slot.get("raw", ""))
                s = ensure_start()
                if s:
                    yield s
                s = close_text()
                if s:
                    yield s
                yield frame({
                    "type": "tool-input-start",
                    "toolCallId": cid,
                    "toolName": name,
                })
                yield frame({
                    "type": "tool-input-available",
                    "toolCallId": cid,
                    "toolName": name,
                    "input": args,
                })
                completed.add(cid)

            output = chunk.content
            try:
                parsed = json.loads(output) if isinstance(output, str) else output
            except (ValueError, TypeError):
                parsed = output
            yield frame({
                "type": "tool-output-available",
                "toolCallId": call_id,
                "output": parsed,
            })

        # ---- 文本增量 ----
        elif isinstance(chunk, AIMessageChunk) and chunk.content:
            text = chunk.content
            if isinstance(text, list):
                text = "".join(
                    p.get("text", "") for p in text if isinstance(p, dict)
                )
            if text:
                s = ensure_start()
                if s:
                    yield s
                s = ensure_text_start()
                if s:
                    yield s
                yield frame({
                    "type": "text-delta",
                    "id": text_id,
                    "delta": text,
                })

    # ---- 收尾 ----
    s = close_text()
    if s:
        yield s
    if not started:
        yield ensure_start()
    yield frame({"type": "finish"})
    yield "data: [DONE]\n\n"
