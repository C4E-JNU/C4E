"""把 SSE 帧流录成产品消息。

为什么录**帧**而不是读 checkpoint：
- 前端看到的每个字、每次工具调用都来自这条帧流；录它，库里的内容与用户当时
  看到的**同源**，刷新后不会出现"过程消失、只剩结论"。
- checkpoint 归内核所有（LangGraph 可能升级表结构），业务表只依赖我们自己
  定义的 UI Message 结构，解耦。

产出的 parts 结构对齐 AI SDK 的 UIMessage：
- {"type": "text", "text": "..."}
- {"type": "reasoning", "text": "..."}
- {"type": "tool-<name>", "toolCallId": "...", "state": "output-available",
   "input": {...}, "output": ...}
"""
from __future__ import annotations

import json
from typing import Any

from app import db


class TurnRecorder:
    def __init__(self, session_id: str, user_text: str) -> None:
        self.session_id = session_id
        self.user_text = (user_text or "").strip()
        self.parts: list[dict[str, Any]] = []
        self._text: dict[str, dict[str, Any]] = {}
        self._reasoning: dict[str, dict[str, Any]] = {}
        self._tools: dict[str, dict[str, Any]] = {}
        self._committed = False

    # ---- 帧解析 ----
    def feed(self, sse: str) -> None:
        for line in sse.splitlines():
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if not raw or raw == "[DONE]":
                continue
            try:
                evt = json.loads(raw)
            except ValueError:
                continue
            self._handle(evt)

    def _handle(self, evt: dict[str, Any]) -> None:
        t = evt.get("type")

        if t == "text-delta":
            tid = evt.get("id") or "text"
            part = self._text.get(tid)
            if part is None:
                part = {"type": "text", "text": ""}
                self._text[tid] = part
                self.parts.append(part)
            part["text"] += evt.get("delta") or ""
            return

        if t == "reasoning-delta":
            rid = evt.get("id") or "reasoning"
            part = self._reasoning.get(rid)
            if part is None:
                part = {"type": "reasoning", "text": ""}
                self._reasoning[rid] = part
                self.parts.append(part)
            part["text"] += evt.get("delta") or ""
            return

        if t == "tool-input-available":
            cid = evt.get("toolCallId") or ""
            name = evt.get("toolName") or "tool"
            part = {
                "type": f"tool-{name}",
                "toolCallId": cid,
                "toolName": name,
                "state": "input-available",
                "input": evt.get("input", {}),
            }
            self._tools[cid] = part
            self.parts.append(part)
            return

        if t == "tool-output-available":
            cid = evt.get("toolCallId") or ""
            part = self._tools.get(cid)
            if part is None:
                part = {
                    "type": "tool-tool",
                    "toolCallId": cid,
                    "toolName": "tool",
                    "state": "output-available",
                    "input": {},
                }
                self._tools[cid] = part
                self.parts.append(part)
            part["output"] = evt.get("output")
            part["state"] = "output-available"
            return

        if t == "tool-output-error":
            cid = evt.get("toolCallId") or ""
            part = self._tools.get(cid)
            if part is not None:
                part["state"] = "output-error"
                part["errorText"] = evt.get("errorText", "")
            return

    # ---- 落库 ----
    def commit(self) -> None:
        if self._committed:
            return
        self._committed = True

        # 去掉空 part（模型只调工具时不会产生正文）
        assistant = [
            p for p in self.parts
            if not (p["type"] in ("text", "reasoning") and not (p.get("text") or "").strip())
        ]
        if not self.user_text and not assistant:
            return

        try:
            if self.user_text:
                db.add_message(self.session_id, "user", [{"type": "text", "text": self.user_text}])
            if assistant:
                db.add_message(self.session_id, "assistant", assistant)
            if self.user_text:
                db.auto_title(self.session_id, self.user_text)
            db.touch_session(self.session_id)
        except Exception:
            # 记录失败不能反过来打断对话流；前端仍拿到了完整帧
            pass
