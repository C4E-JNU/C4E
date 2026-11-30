"""分组文件夹：把「分组」落成磁盘上的真实目录。

主流对照（决定了这个模块该怎么写）：
- Cursor：一个窗口 = 一个文件夹，会话继承该目录做 cwd。
- Claude Code / Codex：会话的 cwd 就是项目目录，工具全在该目录内活动。
- ZCode：task_groups(group_id/title/color) + task_group_members(group_id,
  workspace_path, task_id, sort_order)——分组是标签，但每个成员记着工作区路径。
- WorkBuddy：分组右键有「打开文件夹」，说明分组与目录是一一对应的。

我们按用户的要求把两者合并：分组有名字，也绑定一个文件夹；会话继承分组目录
作为 cwd。不指定文件夹时，在默认工作区（FW2_WORKSPACE）下建一个同名目录。

会话级 cwd 用 ContextVar 而不是给每个工具加参数：
- 工具 schema 是给模型看的，多一个 workspace 参数只会让模型乱填；
- 同一进程内并发跑多个会话时，ContextVar 天然按协程/线程隔离。
"""
from __future__ import annotations

import re
from contextvars import ContextVar, Token
from pathlib import Path

from .config import settings

# 当前这一轮 Agent 的工作目录。None 表示回落到默认工作区。
_cwd: ContextVar[Path | None] = ContextVar("fw2_cwd", default=None)

# Windows / POSIX 下都不能出现在目录名里的字符
_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def workspace_root() -> Path:
    """默认工作区：所有分组的父目录。"""
    return Path(settings.workspace).resolve()


def ensure_workspace() -> Path:
    root = workspace_root()
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_name(name: str) -> str:
    """分组名 → 目录名：去掉非法字符，空名兜底。"""
    cleaned = _BAD.sub("-", name).strip().strip(".")
    return cleaned[:80] or "未命名分组"


def default_group_path(name: str) -> Path:
    """不选文件夹时的落点：默认工作区 / 分组名。

    注意「默认分组」自己也走这条（2026-12-01 修复）：主流 dsh 的默认工作区是
    `<Documents>/deepseek-harness/default-workspace` 叶子目录（default-workspace.ts:16），
    与其他工作区**平级**，绝不是父目录。之前默认分组直接指到 workspace 根，
    导致它能看到所有其他分组的文件（用户报告的隔离问题）。
    """
    return ensure_workspace() / safe_name(name)


def current_cwd() -> Path:
    return _cwd.get() or workspace_root()


def set_cwd(path: str | Path | None) -> Token:
    """进入某一轮对话前调用：把工具的工作目录切到该会话所属分组。"""
    if not path:
        return _cwd.set(None)
    return _cwd.set(Path(path).expanduser().resolve())


def reset_cwd(token: Token) -> None:
    _cwd.reset(token)


def resolve_in(root: str | Path, rel: str) -> Path:
    """在 root 内解析相对路径，越界抛 ValueError（防止 ../ 逃逸）。"""
    base = Path(root).expanduser().resolve()
    target = (base / rel).resolve() if rel else base
    try:
        target.relative_to(base)
    except ValueError:
        raise ValueError(f"路径越界：{rel}") from None
    return target


def ensure_dir(path: str | Path) -> Path:
    """确认目录存在（不存在就建），返回绝对路径。"""
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = workspace_root() / p
    p = p.resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p
