"""工作区检查点：对照 ZCode gitCheckpointService + runtime rewind、dsh session fork。

主流语义（源码已核对）：
- ZCode：每轮之前做 workspace 快照，可回滚到任意历史消息点（消息 + 文件一起回去）；
- dsh：检查点策略是"模型请求、顶层工具副作用、已完成步骤在下个动作前持久化"；
- 共同点：**回滚 = 会话截断 + 文件还原**，二者必须同刀，否则"文件回去了、对话
  没回去"，模型下一轮还会按旧认知继续写。

实现选择（与 ZCode 的差异要讲清楚）：
- ZCode 用 git 做快照；我们不要求工作区是 git 仓库，用 zip 存 data/checkpoints/
  <session>/<turn>.zip（每轮执行前捕获一份）。排除 .c4e/.spill/依赖目录——
  agent 记忆不该被回滚（ZCode 同样不回滚 memory），.spill 是临时溢出文件。
- 保留最近 30 份/会话：工作区小，zip 便宜；太久远的回滚也没人用。
- 回滚的日志截断与内核重建复用编辑/重新生成那套（events.truncate_from +
  agent.rebuild_thread_from_events），一份真相一个投影函数。
"""
from __future__ import annotations

import os
import zipfile
from pathlib import Path

from .config import settings

EXCLUDE_DIRS = {".git", ".venv", "node_modules", ".next", "__pycache__", ".spill", ".c4e", ".workbuddy", "data"}
KEEP = 30


def _root(session_id: str) -> Path:
    p = Path(settings.sqlite_path).parent / "checkpoints" / session_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def _skip(p: Path) -> bool:
    return any(part in EXCLUDE_DIRS or (part.startswith(".") and part not in {".", ".."}) for part in p.parts)


def capture(session_id: str, cwd: Path, turn_id: str) -> Path | None:
    """把工作区当前状态存成 zip。失败不抛（快照是保险，不该弄坏一轮对话）。"""
    root = Path(cwd)
    if not root.exists():
        return None
    target = _root(session_id) / f"{turn_id}.zip"
    try:
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            for dirpath, dirnames, filenames in os.walk(root):
                here = Path(dirpath)
                rel = here.relative_to(root)
                if _skip(rel):
                    dirnames[:] = []
                    continue
                dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS and not d.startswith(".")]
                for name in filenames:
                    f = here / name
                    arc = (rel / name).as_posix()
                    if rel == Path("."):
                        arc = name
                    try:
                        z.write(f, arc)
                    except OSError:
                        continue
        prune(session_id)
        return target
    except Exception:
        return None


def has(session_id: str, turn_id: str) -> bool:
    return _zip(session_id, turn_id).is_file()


def _zip(session_id: str, turn_id: str) -> Path:
    return _root(session_id) / f"{turn_id}.zip"


def restore(session_id: str, cwd: Path, turn_id: str) -> dict[str, object]:
    """把工作区还原成快照状态：zip 覆盖解压 + 删除快照里没有的文件。

    只删"快照里有其父目录"的残留——整个目录被删光的情况按快照树重建后自然为空。
    返回还原/删除的文件数，供审计与 UI 提示。
    """
    zf = _zip(session_id, turn_id)
    if not zf.is_file():
        return {"ok": False, "error": "没有这一轮的文件快照（可能是旧版本时期的对话）", "restored": 0, "removed": 0}
    root = Path(cwd).resolve()
    root.mkdir(parents=True, exist_ok=True)
    restored = removed = 0
    try:
        with zipfile.ZipFile(zf) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            # 先删快照里没有的现存文件（同树对比），再解压覆盖
            keep = set(names)
            for dirpath, dirnames, filenames in os.walk(root):
                here = Path(dirpath)
                rel = here.relative_to(root)
                if _skip(rel):
                    dirnames[:] = []
                    continue
                dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS and not d.startswith(".")]
                for name in filenames:
                    arc = name if rel == Path(".") else (rel / name).as_posix()
                    if arc not in keep:
                        try:
                            (here / name).unlink()
                            removed += 1
                        except OSError:
                            pass
            for n in names:
                dest = (root / n).resolve()
                if not str(dest).startswith(str(root)):
                    continue  # zip 路径逃逸，跳过
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(z.read(n))
                restored += 1
        return {"ok": True, "restored": restored, "removed": removed}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "restored": restored, "removed": removed}


def prune(session_id: str, keep: int = KEEP) -> int:
    """只留最近 keep 份快照。"""
    files = sorted(_root(session_id).glob("*.zip"))
    removed = 0
    for old in files[:-keep] if len(files) > keep else []:
        try:
            old.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def delete_session(session_id: str) -> int:
    """会话删除时清掉全部快照。"""
    root = _root(session_id)
    removed = 0
    for f in root.glob("*.zip"):
        try:
            f.unlink()
            removed += 1
        except OSError:
            pass
    try:
        root.rmdir()
    except OSError:
        pass
    return removed
