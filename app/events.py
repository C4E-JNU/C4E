"""会话事件日志：产品层唯一的真相源。

为什么改（对照 DSH 的 SessionEvent + deriveMessages）：
- 之前每一轮的数据有两个来源：LangGraph checkpoint（内核状态）和 SSE 帧反向
  还原出来的 messages（产品状态）。两者结构不同、写入时机不同，一旦帧顺序变了
  （比如多工具并行、流被中断），还原出来的消息就会歪，且无法证明"库里 == 用户看到的"。
- 现在只追加一条日志：`session_events(seq, session_id, turn_id, type, payload)`。
  消息不是"写"进去的，是从日志**派生**的（derive_messages）。所以：
  * 顺序 = 日志顺序，不需要再猜 part 的结构；
  * 半截回答、失败的工具调用、被中断的轮次，都能原样留在日志里；
  * seq 单调递增，前端断线后按 `since=lastSeq` 续传。

为什么不是"再存一份 messages"：
- 双写就是两个真相。messages 表只在迁移期存在：老库里已有的消息会被转成事件，
  之后只读它做兜底，不再写入。

事件类型（一条 turn 的生命周期）：
    turn/start      {messageId, text}          用户消息（流开始前就写，崩溃也不丢）
    assistant/start {messageId}                这一轮的第一段助手内容
    part/text       {partId, text}             文本段落（整段，不是 delta）
    part/reasoning  {partId, text}             思维链段落
    tool/call       {partId, toolCallId, name, input}
    tool/result     {toolCallId, output, state, errorText}
    present         {items: [...]}             工具声明的产出物（"这个文件是我给的"）
    turn/diff       {items: [...]}             轮次前后目录快照差异（"我实际改了什么"）
    turn/end        {status, durationMs}
    notice          {level, text}              系统提示（如上下文被压缩）
    compact         {summary, keepFrom, ...}   一次压缩：摘要 + 边界消息 id + 省下的量

注意 compact 的语义（对照 dsh 的 compaction）：被压掉的原文**不从日志删除**，
只是新增一条"从 keepFrom 开始才进模型上下文"的记录。日志仍可完整回放，
界面仍显示全部历史——压缩只改变模型看见的投影。
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

from . import db

# ---- 事件类型 ----
TURN_START = "turn/start"
ASSISTANT_START = "assistant/start"
PART_TEXT = "part/text"
PART_REASONING = "part/reasoning"
PART_DATA = "part/data"       # AI SDK 自定义 data part（子智能体面板等进度通道）
PART_IMAGE = "part/image"     # 用户图片附件：只存工作区引用，不存 base64（主流落盘语义）
TOOL_CALL = "tool/call"
TOOL_RESULT = "tool/result"
PRESENT = "present"
TURN_DIFF = "turn/diff"
TURN_END = "turn/end"
NOTICE = "notice"
COMPACT = "compact"


def append(session_id: str, turn_id: str, etype: str, payload: dict[str, Any]) -> int:
    """追加一条事件，返回它的 seq。seq 由 SQLite 自增保证单调。"""
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO session_events (session_id, turn_id, type, payload, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                session_id,
                turn_id,
                etype,
                json.dumps(payload, ensure_ascii=False),
                time.time(),
            ),
        )
        return int(cur.lastrowid or 0)


def begin_turn(
    session_id: str, text: str, message_id: str | None = None, auto_title: bool = True
) -> dict[str, str]:
    """开一轮：先落用户消息，再登记"这一轮在跑"。

    顺序很重要：先写日志再跑模型，浏览器中途关掉也不会出现"我问过但库里没有"。

    message_id：编辑/重新生成场景下沿用客户端那条消息的 id（AI SDK 主流语义，
    客户端 replaceMessage 保持原 id）。不传就新发一个——id 必须双向稳定，
    否则连续两次编辑时第二次在日志里找不到锚点。
    auto_title：首问命名。只有第一轮才允许改名（主流行为，ChatGPT/LibreChat
    都用第一条消息命名）；以前靠"_first_text 永远取第一问"这个 bug 间接实现，
    修掉 bug 后必须显式传入。
    """
    turn_id = f"t_{uuid.uuid4().hex[:12]}"
    message_id = message_id or f"u_{uuid.uuid4().hex[:12]}"
    append(session_id, turn_id, TURN_START, {"messageId": message_id, "text": text})
    if auto_title:
        # 标题在轮次开始就定：用户第一句话就是最好的标题，别等这一轮跑完
        db.auto_title(session_id, text)
    db.mark_running(session_id, turn_id)
    return {"turnId": turn_id, "messageId": message_id}


def end_turn(session_id: str, turn_id: str, status: str, duration_ms: int) -> None:
    append(session_id, turn_id, TURN_END, {"status": status, "durationMs": duration_ms})
    db.clear_running(session_id)


# ---------------- 历史截断（编辑 / 重新生成） ----------------
# AI SDK 主流协议（ai@7 源码核实）：编辑 sendMessage({text, messageId})、
# 重新生成 regenerate({messageId}) 都带 trigger + messageId，客户端把该消息
# 之后的全部消息直接丢弃。服务端参考实现（vercel/ai-chatbot）按 messageId
# 截断持久化历史——这里做同一件事：日志是唯一真相，先截断日志，再由
# agent.rebuild_thread_from_events 重建内核状态。
# 注：分支树/版本切换（ChatGPT 的 1/2 箭头、LibreChat 的树）是特化 UI，
# 用户未要求，不做；截断前弹"覆盖警告"是用户明确要求的特化（无版本树兜底）。


def find_turn_anchor(session_id: str, message_id: str) -> dict[str, Any] | None:
    """messageId → 它所在轮的 TURN_START（seq / turnId / 用户消息 id / 原文）。

    用户消息 id（u_*）记在 TURN_START payload 里；助手消息 id（a_*）记在
    ASSISTANT_START payload 里，要回退到该轮的 TURN_START——无论从哪条
    消息发起截断，主流语义都是"这一轮连同之后全部重来"。
    """
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT seq, turn_id, type, payload FROM session_events "
            "WHERE session_id = ? ORDER BY seq",
            (session_id,),
        ).fetchall()
    turn_start: tuple[int, str, str, str] | None = None  # seq, turnId, messageId, text
    for r in rows:
        try:
            p = json.loads(r["payload"])
        except ValueError:
            p = {}
        if r["type"] == TURN_START:
            if p.get("messageId") == message_id:
                return {
                    "seq": int(r["seq"]),
                    "turnId": r["turn_id"],
                    "messageId": p.get("messageId") or "",
                    "text": p.get("text") or "",
                }
            turn_start = (
                int(r["seq"]), r["turn_id"], p.get("messageId") or "", p.get("text") or "",
            )
        elif turn_start is not None and p.get("messageId") == message_id:
            return {
                "seq": turn_start[0],
                "turnId": turn_start[1],
                "messageId": turn_start[2],
                "text": turn_start[3],
            }
    return None


def truncate_from(session_id: str, seq: int) -> int:
    """把 seq（含）之后的事件全部删除，返回删除条数。

    只删对话日志，不动工作区文件：文件是客观事实，对话是投影。
    覆盖警告里也是这么承诺的（"已写入工作区的文件不会被删除"）。
    """
    with db.connect() as conn:
        cur = conn.execute(
            "DELETE FROM session_events WHERE session_id = ? AND seq >= ?",
            (session_id, int(seq)),
        )
        return int(cur.rowcount or 0)


def list_events(session_id: str, since: int = 0, limit: int = 2000) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT seq, turn_id, type, payload, created_at FROM session_events "
            "WHERE session_id = ? AND seq > ? ORDER BY seq LIMIT ?",
            (session_id, int(since), int(limit)),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            payload = json.loads(r["payload"])
        except ValueError:
            continue
        out.append(
            {
                "seq": int(r["seq"]),
                "turnId": r["turn_id"],
                "type": r["type"],
                "payload": payload,
                "at": int(r["created_at"] * 1000),
            }
        )
    return out


def last_seq(session_id: str) -> int:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS s FROM session_events WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    return int(row["s"])


def has_events(session_id: str) -> bool:
    return last_seq(session_id) > 0


def compaction(session_id: str) -> dict[str, Any] | None:
    """最近一次压缩记录；没有压过返回 None。

    只取最后一条：压缩是叠加的（第二次是在第一次摘要的基础上再压），
    模型侧的投影只需要最新那条边界，历史边界没有意义。
    """
    with db.connect() as conn:
        row = conn.execute(
            "SELECT seq, payload, created_at FROM session_events "
            "WHERE session_id = ? AND type = ? ORDER BY seq DESC LIMIT 1",
            (session_id, COMPACT),
        ).fetchone()
    if not row:
        return None
    try:
        payload = json.loads(row["payload"])
    except ValueError:
        return None
    return {**payload, "seq": int(row["seq"]), "at": int(row["created_at"] * 1000)}


def compactions(session_id: str) -> list[dict[str, Any]]:
    """全部压缩记录（新→旧）：给界面展示「压过几次、各省了多少」。"""
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT seq, payload, created_at FROM session_events "
            "WHERE session_id = ? AND type = ? ORDER BY seq DESC",
            (session_id, COMPACT),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            out.append({**json.loads(r["payload"]), "seq": int(r["seq"]),
                        "at": int(r["created_at"] * 1000)})
        except ValueError:
            continue
    return out


# ---------------- 投影：事件 → UIMessage[] ----------------

def derive_messages(session_id: str) -> list[dict[str, Any]]:
    """把日志投影成前端能直接喂给 useChat 的 UIMessage 数组。

    只做投影，不做任何汇总判断——同一份日志，谁来派生都得到同一个结果。
    """
    events = list_events(session_id)
    if not events:
        return _legacy_messages(session_id)

    messages: list[dict[str, Any]] = []
    assistant: dict[str, Any] | None = None
    tool_parts: dict[str, dict[str, Any]] = {}

    def ensure_assistant(turn_id: str) -> dict[str, Any]:
        nonlocal assistant
        if assistant is None:
            assistant = {"id": f"a_{turn_id}", "role": "assistant", "parts": []}
            messages.append(assistant)
        return assistant

    for ev in events:
        etype = ev["type"]
        p = ev["payload"]
        turn_id = ev["turnId"]

        if etype == TURN_START:
            assistant = None
            text = p.get("text") or ""
            messages.append(
                {
                    "id": p.get("messageId") or f"u_{turn_id}",
                    "role": "user",
                    "parts": [{"type": "text", "text": text}] if text else [],
                }
            )
            continue

        if etype == PART_IMAGE:
            # 图片挂在最近一条用户消息上（和 turn/start 同一轮）
            if messages and messages[-1]["role"] == "user":
                messages[-1]["parts"].append({
                    "type": "image", "image": p.get("path") or "",
                    "mediaType": p.get("mediaType") or "image/png",
                    "name": p.get("name") or "图片",
                    "width": p.get("width") or 0, "height": p.get("height") or 0,
                })
            continue

        if etype == ASSISTANT_START:
            assistant = {
                "id": p.get("messageId") or f"a_{turn_id}",
                "role": "assistant",
                "parts": [],
            }
            messages.append(assistant)
            continue

        if etype == PART_TEXT:
            text = p.get("text") or ""
            if text.strip():
                ensure_assistant(turn_id)["parts"].append({"type": "text", "text": text})
            continue

        if etype == PART_REASONING:
            text = p.get("text") or ""
            if text.strip():
                ensure_assistant(turn_id)["parts"].append({"type": "reasoning", "text": text})
            continue

        if etype == PART_DATA:
            # data part 全量快照：同 partId 取最新一条（append 顺序天然保证）
            ensure_assistant(turn_id)["parts"].append({
                "type": p.get("partType") or "data-subagent",
                "id": p.get("partId") or "",
                "data": p.get("data"),
            })
            continue

        if etype == TOOL_CALL:
            name = p.get("name") or "tool"
            part = {
                "type": f"tool-{name}",
                "toolCallId": p.get("toolCallId") or "",
                "toolName": name,
                "state": "input-available",
                "input": p.get("input", {}),
            }
            tool_parts[part["toolCallId"]] = part
            ensure_assistant(turn_id)["parts"].append(part)
            continue

        if etype == TOOL_RESULT:
            part = tool_parts.get(p.get("toolCallId") or "")
            if part is None:
                continue
            if p.get("state") == "output-error":
                part["state"] = "output-error"
                part["errorText"] = p.get("errorText") or ""
            else:
                part["state"] = "output-available"
                part["output"] = p.get("output")
            continue

    # 空消息（模型只调工具、没有正文）不占位，但带工具的助手消息要保留
    return [m for m in messages if m["parts"]]


def _legacy_messages(session_id: str) -> list[dict[str, Any]]:
    """日志为空时读老表：只有迁移前的历史会话会走到这里。"""
    return db.list_legacy_messages(session_id)


# ---------------- 产物（present 声明 + 轮次 diff） ----------------

def deliverables(session_id: str, limit: int = 300) -> list[dict[str, Any]]:
    """本会话的产出物：先取工具声明（present），再补轮次 diff 里发现的文件。

    DSH 里这两个来源是分开的：`present` 是模型主动说"这是我给你的文件"，
    git 快照 diff 是客观事实"这轮确实改了这些文件"。两个都要，且要能区分。
    """
    events = list_events(session_id)
    out: list[dict[str, Any]] = []
    seen: dict[str, dict[str, Any]] = {}

    def push(item: dict[str, Any], source: str, seq: int) -> None:
        path = item.get("path") or ""
        if not path:
            return
        cur = seen.get(path)
        if cur:
            # 声明优先于 diff：模型说"这是我给你的文件"比"这轮改过它"更准确。
            # 同一来源时保留更新的一条。
            if cur["source"] == "present" and source != "present":
                return
            if cur["source"] == source and cur["seq"] >= seq:
                return
        row = {
            "path": path,
            "title": item.get("title") or path.rsplit("/", 1)[-1],
            "kind": item.get("kind") or "file",
            "source": source,
            "change": item.get("change") or "",
            "size": int(item.get("size") or 0),
            "mtime": int(item.get("mtime") or 0),
            "seq": seq,
        }
        seen[path] = row
        if cur:
            out[out.index(cur)] = row
        else:
            out.append(row)

    for ev in events:
        if ev["type"] == PRESENT:
            for item in ev["payload"].get("items") or []:
                push(item, "present", ev["seq"])
        elif ev["type"] == TURN_DIFF:
            for item in ev["payload"].get("items") or []:
                if item.get("change") == "delete":
                    continue
                push(item, "diff", ev["seq"])

    # 最近声明/最近改动的排前面
    out.sort(key=lambda x: x["seq"], reverse=True)
    return out[:limit]


def turns(session_id: str, limit: int = 20) -> list[dict[str, Any]]:
    """最近的轮次摘要：给上下文计量和"这一轮改了啥"用。"""
    events = list_events(session_id)
    by_turn: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for ev in events:
        tid = ev["turnId"]
        if tid not in by_turn:
            by_turn[tid] = {"turnId": tid, "startSeq": ev["seq"], "parts": 0, "files": 0}
            order.append(tid)
        row = by_turn[tid]
        if ev["type"] in (TURN_START,):
            row["text"] = (ev["payload"].get("text") or "")[:200]
            row["startSeq"] = ev["seq"]
            row["at"] = ev["at"]
        elif ev["type"] in (PART_TEXT, PART_REASONING, TOOL_CALL):
            row["parts"] += 1
        elif ev["type"] == TURN_DIFF:
            row["files"] += len(ev["payload"].get("items") or [])
        elif ev["type"] == TURN_END:
            row["status"] = ev["payload"].get("status")
            row["durationMs"] = ev["payload"].get("durationMs")
    return [by_turn[t] for t in order[-limit:]]


# ---------------- 迁移：老 messages 表 → 事件 ----------------

def migrate_from_messages() -> int:
    """把迁移前的 messages 行转成事件，之后 messages 只作为只读兜底。

    幂等：已经有事件的会话跳过。整体只跑一次，但每次启动都调也没关系。
    """
    moved = 0
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT session_id FROM messages "
            "WHERE session_id NOT IN (SELECT DISTINCT session_id FROM session_events)"
        ).fetchall()
        session_ids = [r["session_id"] for r in rows]

    for sid in session_ids:
        msgs = db.list_legacy_messages(sid)
        if not msgs:
            continue
        turn_id = f"t_mig_{uuid.uuid4().hex[:10]}"
        now = time.time()
        rows_to_insert: list[tuple[str, str, str, str, float]] = []
        for m in msgs:
            msg_id = m.get("id") or f"m_{uuid.uuid4().hex[:10]}"
            if m["role"] == "user":
                text = "".join(
                    p.get("text", "") for p in m["parts"] if p.get("type") == "text"
                )
                rows_to_insert.append(
                    (
                        sid,
                        turn_id,
                        TURN_START,
                        json.dumps({"messageId": msg_id, "text": text}, ensure_ascii=False),
                        now,
                    )
                )
                continue
            rows_to_insert.append(
                (
                    sid,
                    turn_id,
                    ASSISTANT_START,
                    json.dumps({"messageId": msg_id}, ensure_ascii=False),
                    now,
                )
            )
            for part in m["parts"]:
                ptype = part.get("type") or ""
                if ptype == "text":
                    etype, payload = PART_TEXT, {"partId": f"{msg_id}_t", "text": part.get("text", "")}
                elif ptype == "reasoning":
                    etype, payload = PART_REASONING, {"partId": f"{msg_id}_r", "text": part.get("text", "")}
                elif ptype.startswith("tool-"):
                    cid = part.get("toolCallId") or f"c_{uuid.uuid4().hex[:8]}"
                    name = part.get("toolName") or ptype.replace("tool-", "")
                    rows_to_insert.append(
                        (
                            sid,
                            turn_id,
                            TOOL_CALL,
                            json.dumps(
                                {
                                    "partId": f"{msg_id}_{cid}",
                                    "toolCallId": cid,
                                    "name": name,
                                    "input": part.get("input", {}),
                                },
                                ensure_ascii=False,
                            ),
                            now,
                        )
                    )
                    if part.get("state") in ("output-available", "output-error"):
                        rows_to_insert.append(
                            (
                                sid,
                                turn_id,
                                TOOL_RESULT,
                                json.dumps(
                                    {
                                        "toolCallId": cid,
                                        "output": part.get("output"),
                                        "state": part.get("state"),
                                        "errorText": part.get("errorText"),
                                    },
                                    ensure_ascii=False,
                                ),
                                now,
                            )
                        )
                    continue
                else:
                    continue
                rows_to_insert.append(
                    (sid, turn_id, etype, json.dumps(payload, ensure_ascii=False), now)
                )

        if not rows_to_insert:
            continue
        with db.connect() as conn:
            conn.executemany(
                "INSERT INTO session_events (session_id, turn_id, type, payload, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                rows_to_insert,
            )
        moved += len(rows_to_insert)
    return moved
