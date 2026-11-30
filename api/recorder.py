"""把 SSE 帧流记成事件日志。

为什么录**帧**：前端看到的每个字、每次工具调用都来自这条帧流；录它，日志里的
内容与用户当时看到的**同源**，刷新后不会出现"过程消失、只剩结论"。

与上一版的区别（重要）：
- 上一版录成 messages 表的一行（整条消息一个 JSON）。那是一份"结果快照"，
  没有顺序、没有轮次、不能续传，也没法表达"这一轮改了哪些文件"。
- 这一版录成事件：turn/start → assistant/start → part/* → tool/* → present →
  turn/diff → turn/end。每个 part 一条，seq 单调，前端可 since=seq 续传。

为什么在 finally 里落库：流被用户中断、模型报错、浏览器断开，都会走 finally。
半截回答留在日志里比消失好——用户可以接着问"继续"，而不是重来。
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

from app import db, events


class TurnRecorder:
    def __init__(self, session_id: str, turn_id: str) -> None:
        self.session_id = session_id
        self.turn_id = turn_id
        self.parts: list[dict[str, Any]] = []
        self._text: dict[str, dict[str, Any]] = {}
        self._reasoning: dict[str, dict[str, Any]] = {}
        self._tools: dict[str, dict[str, Any]] = {}
        self._data: dict[str, dict[str, Any]] = {}
        self._started = time.time()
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

        # 自定义 data part（子智能体面板等）：同一 id 反复发全量快照，记录只留
        # 最新一份——事件日志要的是"最终长什么样"，不是每一次中间态。
        if t and t.startswith("data-"):
            did = evt.get("id") or t
            part = self._data.get(did)
            if part is None:
                part = {"type": t, "id": did, "data": evt.get("data")}
                self._data[did] = part
                self.parts.append(part)
            else:
                part["data"] = evt.get("data")
            return

    # ---- 落库 ----
    def commit(
        self,
        *,
        status: str = "ok",
        presented: list[dict[str, Any]] | None = None,
        changed: list[dict[str, Any]] | None = None,
    ) -> None:
        if self._committed:
            return
        self._committed = True

        # 去掉空 part（模型只调工具时不会产生正文）
        assistant = [
            p for p in self.parts
            if not (p["type"] in ("text", "reasoning") and not (p.get("text") or "").strip())
        ]

        try:
            if assistant:
                mid = f"a_{uuid.uuid4().hex[:12]}"
                events.append(
                    self.session_id, self.turn_id, events.ASSISTANT_START,
                    {"messageId": mid},
                )
                for i, part in enumerate(assistant):
                    ptype = part["type"]
                    if ptype == "text":
                        events.append(
                            self.session_id, self.turn_id, events.PART_TEXT,
                            {"partId": f"{mid}_t{i}", "text": part.get("text", "")},
                        )
                    elif ptype == "reasoning":
                        events.append(
                            self.session_id, self.turn_id, events.PART_REASONING,
                            {"partId": f"{mid}_r{i}", "text": part.get("text", "")},
                        )
                    elif ptype.startswith("data-"):
                        events.append(
                            self.session_id, self.turn_id, events.PART_DATA,
                            {
                                "partId": part.get("id") or f"{mid}_d{i}",
                                "partType": ptype,
                                "data": part.get("data"),
                            },
                        )
                    elif ptype.startswith("tool-"):
                        cid = part.get("toolCallId") or f"c_{uuid.uuid4().hex[:8]}"
                        name = part.get("toolName") or ptype.replace("tool-", "")
                        events.append(
                            self.session_id, self.turn_id, events.TOOL_CALL,
                            {
                                "partId": f"{mid}_{cid}",
                                "toolCallId": cid,
                                "name": name,
                                "input": part.get("input", {}),
                            },
                        )
                        if part.get("state") in ("output-available", "output-error"):
                            events.append(
                                self.session_id, self.turn_id, events.TOOL_RESULT,
                                {
                                    "toolCallId": cid,
                                    "output": part.get("output"),
                                    "state": part.get("state"),
                                    "errorText": part.get("errorText"),
                                },
                            )

            if presented:
                events.append(
                    self.session_id, self.turn_id, events.PRESENT, {"items": presented}
                )
            if changed:
                events.append(
                    self.session_id, self.turn_id, events.TURN_DIFF, {"items": changed}
                )

            events.end_turn(
                self.session_id, self.turn_id, status,
                int((time.time() - self._started) * 1000),
            )
            db.touch_session(self.session_id)
        except Exception:
            # 记录失败不能反过来打断对话流；前端仍拿到了完整帧
            pass
