"""工作区文件接口：给前端文件树、产物面板和文件悬浮窗用。

安全边界：所有路径必须落在 FW2_WORKSPACE 内，与 tools.py 的 _resolve 同一规则。
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Query

router = APIRouter(prefix="/api/files", tags=["files"])

SKIP_DIRS = {".git", ".venv", "node_modules", ".next", "__pycache__", "data", "dist", "build"}

# 前端能直接预览的文本类型
TEXT_EXT = {
    ".md", ".txt", ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yml", ".yaml",
    ".toml", ".ini", ".cfg", ".css", ".scss", ".html", ".htm", ".sh", ".bat",
    ".sql", ".csv", ".log", ".env", ".gitignore", ".dockerfile", "",
}


def _root() -> Path:
    return Path(os.getenv("FW2_WORKSPACE", ".")).resolve()


def _safe(rel: str) -> Path:
    root = _root()
    target = (root / rel).resolve() if rel else root
    try:
        target.relative_to(root)
    except ValueError:
        raise ValueError("路径越界：必须在工作区内") from None
    return target


def _meta(p: Path, root: Path) -> dict:
    st = p.stat()
    return {
        "name": p.name,
        "path": str(p.relative_to(root)).replace("\\", "/"),
        "type": "dir" if p.is_dir() else "file",
        "size": 0 if p.is_dir() else st.st_size,
        "mtime": int(st.st_mtime),
    }


@router.get("/tree")
def tree(path: str = ""):
    try:
        root = _root()
        target = _safe(path)
        items = []
        for p in sorted(target.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
            if p.name in SKIP_DIRS or p.name.startswith("."):
                continue
            items.append(_meta(p, root))
        return {"path": path, "items": items[:300]}
    except Exception as exc:
        return {"path": path, "items": [], "error": str(exc)}


@router.get("/recent")
def recent(depth: int = 4, limit: int = 300):
    """工作区所有产出文件（按修改时间倒序），供产物面板一次拉取。"""
    try:
        root = _root()
        out: list[dict] = []
        base_depth = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root):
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
                    out.append(_meta(p, root))
                except OSError:
                    continue
        out.sort(key=lambda x: -x["mtime"])
        return {"items": out[:limit], "total": len(out)}
    except Exception as exc:
        return {"items": [], "error": str(exc)}


@router.get("/read")
def read(path: str = Query(...), offset: int = 0, limit: int = 400):
    """返回纯文本（不带行号），行号由前端 gutter 渲染。"""
    try:
        target = _safe(path)
        if not target.is_file():
            return {"error": "不是文件"}
        if target.suffix.lower() not in TEXT_EXT:
            return {"error": f"暂不支持预览 {target.suffix or '无扩展名'} 文件", "binary": True}
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        chunk = lines[offset : offset + limit]
        return {
            "path": path,
            "content": "\n".join(chunk),
            "total": len(lines),
            "offset": offset,
            "limit": limit,
            "size": target.stat().st_size,
        }
    except Exception as exc:
        return {"error": str(exc)}
