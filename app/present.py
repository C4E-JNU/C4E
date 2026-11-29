"""产出物声明：工具主动说"这个文件是我给你的"。

为什么需要（对照 DSH 的 `present` 工具）：
- 之前"产物"面板是按 mtime 倒序列目录，语义是"最近改过的文件"，不是"这一轮
  产生的文件"。用户看到的是噪声，不是结果。
- 让工具自己声明产出，语义才准确：files_write 写出的文件、present_file 主动
  指定的图/表，都进 present 事件；轮次 diff 只是客观兜底。

为什么用 ContextVar 而不是返回值：
- 工具返回值要回给模型，混进"我产出了什么"的元数据会污染上下文；
- ContextVar 按线程隔离，正好对应"一次工具调用发生在哪一轮"。
"""
from __future__ import annotations

from contextvars import ContextVar, Token

_ITEMS: ContextVar[list[dict] | None] = ContextVar("fw2_present", default=None)


def begin() -> Token:
    """一轮开始时调用：拿到一个干净的声明容器。"""
    return _ITEMS.set([])


def reset(token: Token) -> None:
    _ITEMS.reset(token)


def declare(path: str, title: str | None = None, kind: str = "file") -> None:
    """声明一个产出物。同一路径重复声明只留一条（后声明的 title 覆盖）。"""
    items = _ITEMS.get()
    if items is None or not path:
        return
    clean = path.replace("\\", "/").lstrip("./")
    for it in items:
        if it["path"] == clean:
            if title:
                it["title"] = title
            return
    items.append({"path": clean, "title": title or clean.rsplit("/", 1)[-1], "kind": kind})


def drain() -> list[dict]:
    items = _ITEMS.get() or []
    return list(items)
