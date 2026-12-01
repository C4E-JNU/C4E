"""手动压缩：把较早的一段对话压成一条摘要，保留最近若干条。

主流对照（决定这个模块的样子）
------------------------------
- dsh：`command-compact` 提供 `/compact`，不消耗模型轮次；压完报「压掉几条、
  省多少 token」；忙碌时明确拒绝并给出稳定文案；压缩期间用户输入排队不丢。
  压缩产物带稳定 marker，被压掉的原文**留在 session log** 用于回放。
- ZCode：`manual-full-compact` / `auto-full-compact` / `reactive-compact` 三条路径
  共用同一套摘要契约，e2e 里逐条断言压缩后能接着聊。
- Claude Code：摘要按「本会话从之前的对话续接」这段前置语注入，模型不会把摘要
  当成用户新说的话。

一件必须说清楚的事：压缩**不删日志**。日志仍是唯一真相，界面仍显示全部历史；
压缩只改变「模型看得见什么」——新增一条 compact 记录，投影时从 keepFrom 开始取。
这样回放、审计、重新压缩都不丢信息，也不会出现"删了就找不回来"。

和自动压缩的分工：
- 自动（agent.py 的中间件）在中途撞阈值时触发，用户无感，不可控；
- 手动（这里）由用户决定时机，会先做一次工具结果裁剪再摘要——因为用户主动
  压缩时通常正卡在"工具输出太多"，先裁比直接摘要便宜也保真得多。
"""
from __future__ import annotations

import time
from typing import Any

from langchain_core.messages import HumanMessage

from . import context as ctx_util
from . import events
from . import settings_store as store

# 摘要里要保住的东西：丢掉这些，压缩后就等于失忆。与 dsh / Claude Code 的
# 摘要结构一致（SESSION INTENT / SUMMARY / ARTIFACTS / NEXT STEPS）。
DEFAULT_PROMPT = """请把下面这段对话压缩成一份结构化摘要，供后续继续工作时参考。

要求：
1. 只保留对"接着做下去"有用的信息：用户的目标与约束、已经确认的结论、
   改过或产出过的文件（写完整路径）、跑过的关键命令与结果、还没做完的事。
2. 不要复述寒暄、不要评价、不要写"用户问…助手答…"这种流水账。
3. 数字、路径、error 原文这类事实要逐字保留，不要概括。
4. 用中文，按下面四段输出，每段没有内容就写"无"：

## 目标
## 已确认的结论
## 涉及的文件与改动
## 待办

待压缩的对话：
{messages}
"""

# 摘要作为一条 HumanMessage 注入（与 Claude Code 同样的形态）。前置语的作用是
# 让模型知道"这是续接说明，不是用户刚说的话"，避免它对着摘要回答。
PREAMBLE = (
    "本会话是从更早的对话续接的。以下是对早前对话的摘要，原文已不在上下文中；"
    "不要向用户复述摘要本身，基于摘要和随后的对话继续。\n\n"
)


def _render(msgs: list[dict[str, Any]], per_msg: int = 1200) -> str:
    """把消息投影成给摘要器读的纯文本。

    工具输出只留开头：摘要器要的是"做了什么、结论是什么"，不是命令的完整
    stdout；但错误文本要保留尾部，报错通常出现在最后几行。
    """
    lines: list[str] = []
    for m in msgs:
        role = "用户" if m.get("role") == "user" else "助手"
        for p in m.get("parts") or []:
            if not isinstance(p, dict):
                continue
            ptype = str(p.get("type") or "")
            if ptype == "text":
                text = (p.get("text") or "").strip()
                if text:
                    lines.append(f"{role}：{text[:per_msg]}")
            elif ptype.startswith("tool-"):
                name = p.get("toolName") or "tool"
                out = p.get("output")
                if p.get("state") == "output-error":
                    out = p.get("errorText") or "执行失败"
                body = out if isinstance(out, str) else str(out or "")
                body = body.strip()
                if len(body) > 600:
                    body = body[:400] + f"\n…（中间省略 {len(body) - 600} 字）…\n" + body[-200:]
                lines.append(f"[工具 {name}] {body}")
            elif ptype == "image":
                lines.append(f"[图片] {p.get('name') or '图片'}")
    return "\n".join(lines)


def _clip(text: str, max_tokens: int) -> str:
    """摘要输入也要控量：超了保留首尾，中间折掉。

    为什么不用 ctx.spill：那份是给模型读的替身文件，摘要器只需要一次性读入，
    多一次落盘反而给工作区留垃圾。
    """
    tokens = ctx_util.count_tokens(text)
    if tokens <= max_tokens:
        return text
    # 粗估换算成字符：CJK 约 1 token/字，按最坏情况取 1:1
    keep = max(2000, int(max_tokens * 0.9))
    head = int(keep * 0.6)
    tail = keep - head
    return (
        text[:head]
        + f"\n\n…（中间约 {tokens - keep} tokens 已省略）…\n\n"
        + text[-tail:]
    )


def _summarize(text: str, cfg: dict[str, Any]) -> str:
    """调一次模型出摘要。失败就抛，由调用方决定怎么报错。

    不在这里兜底成"固定模板摘要"：模板摘要看着永远成功，实际把信息压成了
    空话，用户还以为压缩成功了——这种假成功比失败更糟。
    """
    from .agent import _build_model  # 延迟导入：agent 依赖本模块的反方向不存在

    prompt = str(cfg.get("ctx.summaryPrompt") or "").strip() or DEFAULT_PROMPT
    if "{messages}" not in prompt:
        prompt = prompt + "\n\n{messages}"
    body = prompt.replace("{messages}", text)
    model = _build_model(cfg)
    reply = model.invoke([HumanMessage(content=body)])
    content = getattr(reply, "content", reply)
    if isinstance(content, list):
        content = "".join(
            b.get("text", "") if isinstance(b, dict) else str(b) for b in content
        )
    summary = str(content).strip()
    if not summary:
        raise RuntimeError("模型返回了空摘要")
    return summary


def summarize_now(session_id: str, keep: int | None = None,
                  cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """立刻压一次。返回统计；不可压时 ok=False 并带原因。

    顺序：先裁旧工具结果 → 再摘要。用户主动压缩往往就是因为工具输出堆太多，
    裁完可能已经不需要摘要器出手了（dsh 的 pruner 也是这个思路）。
    """
    from .agent import rebuild_thread_from_events

    cfg = cfg or store.values()
    keep = int(keep if keep is not None else cfg["ctx.keepMessages"])
    keep = max(2, keep)

    before_msgs = events.derive_messages(session_id)
    before_tokens = ctx_util.count_message_tokens(before_msgs)
    # 至少要有"可压的一段 + 要保留的一段"，否则压了等于没压
    if len(before_msgs) <= keep + 1:
        return {"ok": False, "detail": "没有可压缩的历史（当前消息数不足）",
                "items": 0, "before": before_tokens, "after": before_tokens}

    head = before_msgs[:-keep]
    tail = before_msgs[-keep:]
    raw = _render(head)
    if not raw.strip():
        return {"ok": False, "detail": "更早的消息里没有可摘要的文字",
                "items": 0, "before": before_tokens, "after": before_tokens}

    text = _clip(raw, int(cfg["ctx.trimToSummarize"]))
    summary = _summarize(text, cfg)

    after_tokens = (
        ctx_util.count_tokens(PREAMBLE + summary)
        + ctx_util.count_message_tokens(tail)
    )
    # 短会话压了反而更占：摘要本身 + 前置语也要花额度。这种时候如实拒绝，
    # 而不是写一条「已压缩，省 0 tokens」的记录——那是假成功。
    if after_tokens >= before_tokens:
        return {
            "ok": False,
            "detail": "历史还太短：摘要本身也要占额度，压缩后不会更省",
            "items": 0, "before": before_tokens, "after": before_tokens,
        }
    payload = {
        "summary": summary,
        "keepFrom": tail[0].get("id") or "",
        "items": len(head),
        "before": before_tokens,
        "after": after_tokens,
        "saved": max(0, before_tokens - after_tokens),
        "manual": True,
        "at": int(time.time() * 1000),
    }
    events.append(session_id, "compact", events.COMPACT, payload)
    # 日志变了就要重建内核状态：否则 checkpointer 里仍是压缩前的全量历史，
    # 成了"界面压了、模型没压"（与编辑历史同一个坑）
    rebuild_thread_from_events(session_id)
    return {"ok": True, "detail": "已压缩", **payload}


def describe(session_id: str) -> dict[str, Any]:
    """给界面用的压缩概况：压过几次、上次省了多少、边界之后还有多少条。"""
    history = events.compactions(session_id)
    if not history:
        return {"count": 0, "last": None, "history": []}
    last = history[0]
    return {
        "count": len(history),
        "last": last,
        "history": history[:10],
    }


def effective(session_id: str) -> dict[str, Any]:
    """模型实际看到的量 vs 日志里的全量。

    界面上的占用条必须显示**模型实际看到多少**：压过之后还按全量显示，
    用户会看到一个永远降不下来的数字，以为压缩没生效。
    """
    all_msgs = events.derive_messages(session_id)
    raw_tokens = ctx_util.count_message_tokens(all_msgs)
    raw_count = len(all_msgs)
    comp = events.compaction(session_id)
    if not comp or not comp.get("keepFrom"):
        return {"tokens": raw_tokens, "count": raw_count,
                "rawTokens": raw_tokens, "rawCount": raw_count, "compacted": False}
    idx = next((i for i, m in enumerate(all_msgs) if m.get("id") == comp["keepFrom"]), None)
    if idx is None:
        return {"tokens": raw_tokens, "count": raw_count,
                "rawTokens": raw_tokens, "rawCount": raw_count, "compacted": False}
    tail = all_msgs[idx:]
    tokens = ctx_util.count_tokens(PREAMBLE + str(comp.get("summary") or "")) + \
        ctx_util.count_message_tokens(tail)
    return {"tokens": tokens, "count": len(tail) + 1,
            "rawTokens": raw_tokens, "rawCount": raw_count, "compacted": True}
