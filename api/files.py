"""分组目录文件接口：给前端文件树、产物面板和文件悬浮窗用。

安全边界（很重要）：
- 只能读「默认工作区」以及「已注册分组的目录」。前端传 root 只是选择范围，
  不是授权凭证；任意 root 会先和库里的分组路径比对，对不上直接拒绝。
- 相对路径解析后必须仍在 root 内，`../` 逃逸一律拒绝。

为什么 root 从"进程环境变量"改成"请求参数"：
分组即项目文件夹，每个任务的产物在它自己的分组目录里。右侧"查看工作区文件 /
查看所有产物"必须按当前任务的分组取数，而不是全机共用一个根。
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Query

from app import db, paths

router = APIRouter(prefix="/api/files", tags=["files"])

SKIP_DIRS = {".git", ".venv", "node_modules", ".next", "__pycache__", "data", "dist", "build"}

# 前端能直接预览的文本类型
TEXT_EXT = {
    ".md", ".txt", ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yml", ".yaml",
    ".toml", ".ini", ".cfg", ".css", ".scss", ".html", ".htm", ".sh", ".bat",
    ".sql", ".csv", ".log", ".env", ".gitignore", ".dockerfile", "",
}


def _allowed_roots() -> set[str]:
    """默认工作区 + 所有已注册分组目录（都解析成绝对路径）。"""
    allowed = {str(paths.workspace_root())}
    for raw in db.group_paths():
        try:
            allowed.add(str(Path(raw).expanduser().resolve()))
        except OSError:
            continue
    return allowed


def _root(raw: str | None) -> Path:
    base = paths.workspace_root()
    if not raw:
        return base
    p = Path(raw).expanduser().resolve()
    if str(p) in _allowed_roots():
        return p
    # 工作区内的子目录也放行（分组目录可能是工作区的子目录，这里再兜一层）
    try:
        p.relative_to(base)
        return p
    except ValueError:
        pass
    raise ValueError("该目录未注册为分组，拒绝访问")


def _meta(p: Path, root: Path) -> dict:
    st = p.stat()
    rel = p.relative_to(root)
    return {
        "name": p.name,
        "path": str(rel).replace("\\", "/"),
        "type": "dir" if p.is_dir() else "file",
        "size": 0 if p.is_dir() else st.st_size,
        "mtime": int(st.st_mtime),
    }


@router.get("/tree")
def tree(path: str = "", root: str = ""):
    try:
        base = _root(root)
        target = paths.resolve_in(base, path)
        items = []
        for p in sorted(target.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
            if p.name in SKIP_DIRS or p.name.startswith("."):
                continue
            items.append(_meta(p, base))
        return {"path": path, "root": str(base), "items": items[:300]}
    except Exception as exc:
        return {"path": path, "items": [], "error": str(exc)}


@router.get("/recent")
def recent(root: str = "", depth: int = 6, limit: int = 300):
    """分组里的产出文件（按修改时间倒序），供产物面板一次拉取。"""
    try:
        base = _root(root)
        out: list[dict] = []
        base_depth = len(base.parts)
        for dirpath, dirnames, filenames in os.walk(base):
            here = Path(dirpath)
            level = len(here.parts) - base_depth
            dirnames[:] = [
                d for d in dirnames
                if d not in SKIP_DIRS and not d.startswith(".") and level + 1 < depth
            ]
            for name in filenames:
                if name.startswith("."):
                    continue
                p = here / name
                try:
                    out.append(_meta(p, base))
                except OSError:
                    continue
        out.sort(key=lambda x: -x["mtime"])
        return {"root": str(base), "items": out[:limit], "total": len(out)}
    except Exception as exc:
        return {"items": [], "error": str(exc)}


@router.get("/read")
def read(path: str = Query(...), root: str = "", offset: int = 0, limit: int = 400):
    """返回纯文本（不带行号），行号由前端 gutter 渲染。"""
    try:
        base = _root(root)
        target = paths.resolve_in(base, path)
        if not target.is_file():
            return {"error": "不是文件"}
        if target.suffix.lower() not in TEXT_EXT:
            return {"error": f"暂不支持预览 {target.suffix or '无扩展名'} 文件", "binary": True}
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        chunk = lines[offset : offset + limit]
        return {
            "path": path,
            "root": str(base),
            "content": "\n".join(chunk),
            "total": len(lines),
            "offset": offset,
            "limit": limit,
            "size": target.stat().st_size,
        }
    except Exception as exc:
        return {"error": str(exc)}
