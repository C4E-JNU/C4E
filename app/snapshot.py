"""轮次前后目录指纹：客观回答"这一轮到底改了什么"。

对照 DSH：每轮开始/结束各打一次 git 快照，用 diff 得到改动清单。
我们没有把用户目录变成 git 仓库的权限（那是入侵），改用轻量指纹：
`相对路径 → (size, mtime_ns)`。同一轮内内容变了 mtime 必然变，够用且零副作用。

为什么不用内容哈希：产物面板要回答的是"哪些文件动了"，不是"内容是否逐字节一致"；
全量读一遍会把每轮拖慢一个数量级。

为什么不用 mtime 排序代替：mtime 只能给出"最近改过"，分不清"这一轮改的"和
"上一轮改的、这轮又被读了一次"。有前后两份指纹才能算出增量。
"""
from __future__ import annotations

import os
from pathlib import Path

from .context import SPILL_DIR

SKIP_DIRS = {
    ".git", ".venv", "node_modules", ".next", "__pycache__", "dist", "build",
    "data", SPILL_DIR,
}
MAX_FILES = 4000
MAX_DEPTH = 6


def take(root: Path | str) -> dict[str, tuple[int, int]]:
    """给目录打一份指纹。目录不存在返回空表。"""
    base = Path(root)
    if not base.is_dir():
        return {}
    out: dict[str, tuple[int, int]] = {}
    base_depth = len(base.parts)
    for dirpath, dirnames, filenames in os.walk(base):
        here = Path(dirpath)
        level = len(here.parts) - base_depth
        dirnames[:] = [
            d for d in dirnames
            if d not in SKIP_DIRS and not d.startswith(".") and level + 1 <= MAX_DEPTH
        ]
        for name in filenames:
            if name.startswith("."):
                continue
            p = here / name
            try:
                st = p.stat()
            except OSError:
                continue
            rel = str(p.relative_to(base)).replace("\\", "/")
            out[rel] = (st.st_size, st.st_mtime_ns)
            if len(out) >= MAX_FILES:
                return out
    return out


def diff(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> list[dict]:
    """比较两份指纹，返回 [{path, change, size, mtime}]，按路径排序。"""
    items: list[dict] = []
    for rel, (size, mtime) in after.items():
        old = before.get(rel)
        if old is None:
            change = "add"
        elif old != (size, mtime):
            change = "modify"
        else:
            continue
        items.append(
            {
                "path": rel,
                "change": change,
                "size": size,
                "mtime": int(mtime / 1_000_000_000),
            }
        )
    for rel in before:
        if rel not in after:
            items.append({"path": rel, "change": "delete", "size": 0, "mtime": 0})
    items.sort(key=lambda x: (x["change"] == "delete", x["path"]))
    return items
