"""工作区文件接口：给前端文件树和文件悬浮窗用。

安全边界：所有路径必须落在 FW2_WORKSPACE 内，与 tools.py 的 _resolve 同一规则。
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Query

router = APIRouter(prefix="/api/files", tags=["files"])

SKIP_DIRS = {".git", ".venv", "node_modules", ".next", "__pycache__", "data", "dist", "build"}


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


@router.get("/tree")
def tree(path: str = ""):
    try:
        target = _safe(path)
        items = []
        for p in sorted(target.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
            if p.name in SKIP_DIRS or p.name.startswith("."):
                continue
            items.append(
                {
                    "name": p.name,
                    "path": str(p.relative_to(_root())).replace("\\", "/"),
                    "type": "dir" if p.is_dir() else "file",
                }
            )
        return {"path": path, "items": items[:300]}
    except Exception as exc:
        return {"path": path, "items": [], "error": str(exc)}


@router.get("/read")
def read(path: str = Query(...), offset: int = 0, limit: int = 200):
    try:
        target = _safe(path)
        if not target.is_file():
            return {"error": "不是文件"}
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        chunk = lines[offset : offset + limit]
        body = "\n".join(f"{offset + i + 1:>4}  {line}" for i, line in enumerate(chunk))
        return {
            "path": path,
            "content": body,
            "total": len(lines),
            "offset": offset,
            "limit": limit,
        }
    except Exception as exc:
        return {"error": str(exc)}
