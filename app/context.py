"""上下文三件套：计量、落盘、压缩。

对照 DSH（tokenMeter / spill / compaction 是三个独立包）和主流 Agent 产品
（Claude Code / Cursor 都有"大结果落盘 + 历史摘要"），我们之前只做了"工具返回
截断"，这是不够的：
- 截断会让模型永远看不到被截掉的那段，任务直接做不下去；
- 不计量就不知道离上限还有多远，无法解释"为什么它开始忘事"；
- 不压缩则长会话必然撞墙，而且撞墙时是报错，不是降级。

三件事的分工：
1. count_tokens：粗估。CJK 一字约一 token，ASCII 约 3.6 字符一 token。
   不做精确 tokenizer——估算误差 10% 对"还剩多少额度"这个用途足够。
2. spill：单个工具结果超过阈值就写进 `<分组目录>/.spill/`，只把首尾 + 路径给
   模型，需要细节时它自己用 files_read 去读。文件是真的，不丢信息。
3. 压缩：不手写摘要逻辑，交给 LangChain 的中间件（见 agent.py），这里只提供
   预算/触发点这类共用算式。阈值、保留条数、落盘大小全部来自设置页（settings_store）。
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from . import settings_store as store
from .paths import current_cwd

SPILL_DIR = ".spill"

_SAFE = re.compile(r"[^0-9A-Za-z_\-]+")


def count_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = sum(1 for ch in text if ord(ch) > 0x2E80)
    return int(cjk + (len(text) - cjk) / 3.6) + 1


def count_message_tokens(messages: list[dict]) -> int:
    total = 0
    for m in messages:
        for part in m.get("parts") or []:
            ptype = part.get("type") or ""
            if ptype in ("text", "reasoning"):
                total += count_tokens(part.get("text") or "")
            elif ptype.startswith("tool-"):
                total += count_tokens(str(part.get("input") or ""))
                total += count_tokens(str(part.get("output") or ""))
    return total


def budget() -> int:
    return int(store.get("ctx.budget"))


def trigger_tokens() -> int:
    """压缩触发点 = 预算 × 触发比，与 agent.py 建中间件时用的是同一个算式。"""
    values = store.values()
    return max(2000, int(values["ctx.budget"] * values["ctx.compactAt"]))


def ratio(tokens: int) -> float:
    b = budget()
    return round(tokens / b, 4) if b else 0.0


def spill(name: str, text: str, limit_tokens: int | None = None) -> str:
    """超大工具结果落盘，返回"首尾 + 路径"的替身文本。

    参数来自设置页（阈值/首尾行数）。关掉落盘时不假装保留全文——直接硬截断，
    并在文本里说清楚被截掉了多少，模型才知道"要不要换个方式取数据"。
    落盘失败（只读目录等）同样退回硬截断：宁可少给信息，也不能让工具报错。
    """
    values = store.values()
    limit = int(limit_tokens if limit_tokens is not None else values["ctx.spillTokens"])
    tokens = count_tokens(text)
    if tokens <= limit:
        return text

    if not values["ctx.spill"]:
        return (
            text[: limit * 4]
            + f"\n... [结果约 {tokens} tokens，超过 {limit}；落盘已关闭，只保留前 {limit * 4} 字符]"
        )

    try:
        root = current_cwd()
        folder = root / SPILL_DIR
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        fname = f"{_SAFE.sub('-', name).strip('-') or 'result'}-{stamp}.txt"
        (folder / fname).write_text(text, encoding="utf-8")
        rel = f"{SPILL_DIR}/{fname}"
    except OSError:
        return text[:4000] + f"\n... [已截断，原结果约 {tokens} tokens]"

    head_lines = int(values["ctx.spillHead"])
    tail_lines = int(values["ctx.spillTail"])
    lines = text.splitlines()
    head = "\n".join(lines[:head_lines])
    tail = "\n".join(lines[-tail_lines:]) if tail_lines and len(lines) > head_lines else ""
    body = f"[结果较大：约 {tokens} tokens / {len(lines)} 行，全文已落盘到 {rel}]\n{head}"
    if tail:
        body += f"\n...（中间省略 {max(0, len(lines) - head_lines - tail_lines)} 行）...\n{tail}"
    body += f"\n[需要细节用 files_read 读 {rel}，可按 offset 分段]"
    return body


def spill_files(root: Path | None = None) -> list[dict]:
    """当前分组里落盘过的大结果，给上下文接口与产物面板兜底。"""
    base = (root or current_cwd()) / SPILL_DIR
    if not base.is_dir():
        return []
    out = []
    for p in sorted(base.glob("*.txt"), key=lambda x: -x.stat().st_mtime)[:50]:
        st = p.stat()
        out.append({"name": p.name, "path": f"{SPILL_DIR}/{p.name}", "size": st.st_size,
                    "mtime": int(st.st_mtime)})
    return out
