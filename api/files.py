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

import mimetypes
import os
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, Query, UploadFile
from fastapi.responses import FileResponse

from app import db, media, paths

router = APIRouter(prefix="/api/files", tags=["files"])

# 依赖/构建产物目录：IDE 资源管理器也默认排除这些（.git / node_modules / venv）。
# 不再隐藏 "data" 和点开头文件——那是用户的数据与配置目录（IDE 式全量可见），
# 2026-12-01 按用户要求放开，文件树要像 IDE 的项目选择器一样看到全部。
SKIP_DIRS = {".git", ".venv", "node_modules", ".next", "__pycache__", "dist", "build"}

# 前端能直接预览的文本类型（兜底用：/read 现在按二进制探测，不再硬卡白名单）
TEXT_EXT = {
    ".md", ".markdown", ".txt", ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yml", ".yaml",
    ".toml", ".ini", ".cfg", ".css", ".scss", ".html", ".htm", ".sh", ".bat", ".sql",
    ".csv", ".tsv", ".log", ".env", ".gitignore", ".dockerfile", ".xml", ".svg", ".tex",
    ".r", ".go", ".rs", ".java", ".c", ".h", ".cpp", ".php", ".rb", ".kt", ".swift", "",
}

# 浏览器能直接显示为资源的类型（走 /raw 端点，按 inline 返回）
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".bmp", ".ico", ".svg"}
MEDIA_EXT = {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".mp4", ".webm", ".mov", ".m4v"}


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
    allowed = _allowed_roots()
    if str(p) in allowed:
        return p
    # 只放行「已注册分组目录」与工作区根本身，不再无条件放行工作区的任意子目录
    # （2026-12-01 修复：之前 relative_to(base) 命中就放行，等于默认分组/任何请求
    #  都能靠传 root 翻遍所有分组的文件）。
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
            if p.name in SKIP_DIRS:
                continue
            items.append(_meta(p, base))
        return {"path": path, "root": str(base), "items": items[:500]}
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
                if d not in SKIP_DIRS and level + 1 < depth
            ]
            for name in filenames:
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
    """返回纯文本（不带行号），行号由前端 gutter 渲染。

    2026-12-01 从扩展名白名单改为**二进制探测**（IDE 语义：资源管理器显示一切
    文件，预览器按内容分发）：读前 8KB，含 NUL 字节视为二进制（返回 binary=true，
    前端给下载入口）；否则按 UTF-8 全文返回。任意扩展名的文本文件都能预览。
    """
    try:
        base = _root(root)
        target = paths.resolve_in(base, path)
        if not target.is_file():
            return {"error": "不是文件"}
        size = target.stat().st_size
        with target.open("rb") as fh:
            probe = fh.read(8192)
        if b"\x00" in probe:
            return {
                "path": path, "root": str(base), "binary": True,
                "error": "二进制文件，暂不支持直接预览，可下载查看",
                "size": size,
            }
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        chunk = lines[offset : offset + limit]
        return {
            "path": path,
            "root": str(base),
            "content": "\n".join(chunk),
            "total": len(lines),
            "offset": offset,
            "limit": limit,
            "size": size,
        }
    except Exception as exc:
        return {"error": str(exc)}


@router.post("/upload")
async def upload(root: str = "", file: UploadFile = File(...)):
    """把用户上传的文件存进工作区（对照 dsh file-upload / ZCode attachments 的主流语义）。

    - 只落在已注册的分组目录或默认工作区（复用 _root 的授权逻辑，root 不是凭证）
    - 文件名只取 basename，杜绝路径逃逸；重名自动加序号，不覆盖已有文件
    - 上限 20MB：聊天上传是"给 Agent 用的素材"，不是网盘
    返回相对路径，前端把它以 @path 插进输入框，模型用 files_read 读。
    """
    MAX = 20 * 1024 * 1024
    try:
        base = _root(root)
        base.mkdir(parents=True, exist_ok=True)
        raw_name = Path(file.filename or "").name  # basename：Windows 盘符/分隔符全去掉
        if not raw_name or raw_name in {".", ".."}:
            return {"error": "文件名无效"}
        target = base / raw_name
        stem, suffix = target.stem, target.suffix
        n = 1
        while target.exists():
            target = base / f"{stem} ({n}){suffix}"
            n += 1
        size = 0
        with target.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX:
                    out.close()
                    target.unlink(missing_ok=True)
                    return {"error": f"超过 20MB 上限（{raw_name}）"}
                out.write(chunk)
        rel = target.relative_to(base).as_posix()
        return {"path": rel, "name": target.name, "size": size, "root": str(base)}
    except Exception as exc:
        return {"error": str(exc)}


@router.post("/upload-image")
async def upload_image(root: str = "", file: UploadFile = File(...)):
    """图片附件：按 magic bytes 验类型，落到工作区 .c4e/images/，返回引用。

    与 /upload 的区别：/upload 是"素材文件，用 @路径读"，这里返回的引用会作为
    image part 直接进模型请求（主流三段式：中立引用 → adapter → provider wire）。
    base64 不进事件日志，刷新后从路径读回——对齐 dsh 落盘附件 / ZCode localPath。
    """
    try:
        base = _root(root)  # 复用授权：只能落在已注册分组目录或默认工作区
        raw = await file.read(media.MAX_IMAGE_BYTES + 1)
        ref = media.save_image(base, raw, name=file.filename or "image.png",
                               media=file.content_type or None)
        return {
            "type": "image",
            "path": ref.path,
            "mediaType": ref.media_type,
            "name": ref.name,
            "size": ref.size,
            "sha256": ref.sha256,
            "width": ref.width,
            "height": ref.height,
        }
    except Exception as exc:
        return {"error": str(exc)}


@router.get("/raw")
def raw(path: str = Query(...), root: str = "", download: bool = False):
    """原始字节：图片 / PDF / 音视频 / 字体这些"浏览器自己能显示"的类型。

    只给前端预览用，所以：
    - 媒体类型按扩展名推断，推不出来就 application/octet-stream（浏览器不会猜成 html）
    - 一律 inline + no-store，下载要显式加 download=1（带 Content-Disposition）
    - HTML/SVG 也走这里，但前端必须放进 sandbox iframe，不能当同源文档执行
    """
    try:
        base = _root(root)
        target = paths.resolve_in(base, path)
        if not target.is_file():
            return {"error": "不是文件"}
        suffix = target.suffix.lower()
        media = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if suffix in {".md", ".markdown"}:
            media = "text/markdown; charset=utf-8"
        headers = {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'; img-src data: blob:; "
                                       "style-src 'unsafe-inline'",
        }
        if download or media == "application/octet-stream":
            headers["Content-Disposition"] = (
                f"attachment; filename*=UTF-8''{quote(target.name)}"
            )
        return FileResponse(target, media_type=media, headers=headers)
    except Exception as exc:
        return {"error": str(exc)}
