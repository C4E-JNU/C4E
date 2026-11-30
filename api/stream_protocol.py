"""LangGraph 事件 → AI SDK UI Message Stream v1 协议帧。

协议来自 AI SDK 官方文档（2026）：
- 每条帧是 SSE:  data: {json}\n\n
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

多轮工具调用的坑（实测踩到）：
- `tool_call_chunks[].index` 只在**单轮**内唯一。agent 循环里第二轮又从 0 开始，
  如果用 index 当累积键，第二轮会覆盖第一轮，且 `_done` 标记残留，
  导致第二个工具只有 output 没有 input，前端报
  "No tool invocation found for tool call ID"。
- 因此累积键必须是 tool_call_id；index 只用来把"无 id 的参数片段"接回本轮的 id。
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
    started = False

    text_open = False
    text_seq = 0
    text_id = f"text_{msg_id}_0"

    # 深度思考：DeepSeek reasoner 把思维链放在 additional_kwargs.reasoning_content。
    # 普通 chat 模型没有这一段，帧就不会出现——前端按 part 类型渲染，天然兼容。
    reasoning_open = False
    reasoning_id = f"rs_{msg_id}"

    # 工具调用：tool_call_id → {name, raw}
    calls: dict[str, dict[str, Any]] = {}
    # 本轮 index → tool_call_id（每轮重置，解决 index 复用）
    index_to_id: dict[int, str] = {}

    def ensure_start():
        nonlocal started
        if not started:
            started = True
            return frame({"type": "start", "messageId": msg_id})
        return ""

    def ensure_text_start():
        nonlocal text_open, text_id, text_seq
        if not text_open:
            text_open = True
            text_id = f"text_{msg_id}_{text_seq}"
            text_seq += 1
            return frame({"type": "text-start", "id": text_id})
        return ""

    def close_text():
        nonlocal text_open
        if text_open:
            text_open = False
            return frame({"type": "text-end", "id": text_id})
        return ""

    def close_reasoning():
        nonlocal reasoning_open
        if reasoning_open:
            reasoning_open = False
            return frame({"type": "reasoning-end", "id": reasoning_id})
        return ""

    for chunk, meta in langgraph_stream:
        # ---- 工具调用：按 id 累积参数 ----
        if isinstance(chunk, AIMessageChunk):
            tccs = getattr(chunk, "tool_call_chunks", None) or []
            for tcc in tccs:
                if not isinstance(tcc, dict):
                    tcc = dict(tcc)
                idx = int(tcc.get("index", 0) or 0)
                cid = tcc.get("id")
                if cid:
                    # 新的一轮 / 新的调用：登记 id，并重置本轮的 index 映射起点
                    index_to_id[idx] = cid
                    slot = calls.setdefault(cid, {"name": "", "raw": ""})
                    if tcc.get("name"):
                        slot["name"] = tcc["name"]
                    if not slot.get("_announced"):
                        # 参数一开始流就宣告卡片：主流协议（AI SDK v5+）的
                        # tool-input-start / tool-input-delta 就是干这个的。
                        # 等工具跑完才发卡片，用户会以为这几十秒"卡死了"。
                        slot["_announced"] = True
                        s = ensure_start()
                        if s:
                            yield s
                        s = close_reasoning()
                        if s:
                            yield s
                        s = close_text()
                        if s:
                            yield s
                        yield frame({
                            "type": "tool-input-start",
                            "toolCallId": cid,
                            "toolName": slot["name"] or "tool",
                        })
                else:
                    cid = index_to_id.get(idx)
                    if not cid:
                        # 没有 id 也没有映射：无法归属，跳过该片段
                        continue
                    slot = calls.setdefault(cid, {"name": "", "raw": ""})

                if tcc.get("name") and not slot["name"]:
                    slot["name"] = tcc["name"]
                delta = tcc.get("args") or ""
                if delta:
                    slot["raw"] += delta
                    if slot.get("_announced"):
                        yield frame({
                            "type": "tool-input-delta",
                            "toolCallId": cid,
                            "inputTextDelta": delta,
                        })

        # ---- 工具结果：先补 input 帧，再发 output ----
        if isinstance(chunk, ToolMessage):
            cid = chunk.tool_call_id
            slot = calls.get(cid)
            if slot is None:
                # 兜底：没有对应 AIMessageChunk（如恢复执行），也要补齐 input 帧，
                # 否则 AI SDK 会因为"没有对应工具调用"直接报错中断整条流。
                slot = {"name": "tool", "raw": "", "_synthetic": True}
                calls[cid] = slot

            if not slot.get("_done"):
                slot["_done"] = True
                name = slot.get("name") or "tool"
                raw = slot.get("raw", "")
                args = _parse_args(raw) if not slot.get("_synthetic") else {}

                s = ensure_start()
                if s:
                    yield s
                s = close_reasoning()
                if s:
                    yield s
                s = close_text()
                if s:
                    yield s

                if not slot.get("_announced"):
                    # 兜底：参数从未流过（恢复执行等场景），补一张完整卡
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

            output = chunk.content
            try:
                parsed = json.loads(output) if isinstance(output, str) else output
            except (ValueError, TypeError):
                parsed = output
            yield frame({
                "type": "tool-output-available",
                "toolCallId": cid,
                "output": parsed,
            })

        # ---- 思维链 / 文本增量 ----
        elif isinstance(chunk, AIMessageChunk):
            reasoning = (chunk.additional_kwargs or {}).get("reasoning_content")
            if reasoning:
                s = ensure_start()
                if s:
                    yield s
                if not reasoning_open:
                    s = close_text()
                    if s:
                        yield s
                    reasoning_open = True
                    yield frame({"type": "reasoning-start", "id": reasoning_id})
                yield frame({
                    "type": "reasoning-delta",
                    "id": reasoning_id,
                    "delta": reasoning,
                })

            text = chunk.content
            if isinstance(text, list):
                text = "".join(
                    p.get("text", "") for p in text if isinstance(p, dict)
                )
            if text:
                s = ensure_start()
                if s:
                    yield s
                s = close_reasoning()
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
    s = close_reasoning()
    if s:
        yield s
    s = close_text()
    if s:
        yield s
    if not started:
        yield ensure_start()
    yield frame({"type": "finish"})
    yield "data: [DONE]\n\n"
