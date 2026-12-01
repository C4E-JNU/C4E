"""AGENTS.md 自动加载：用户级 + 项目级约定文件。

主流对照（决定加载规则）
------------------------
- dsh `packages/context/agent-instructions`：加载用户全局与项目级
  `AGENTS.md` 兼容文件；首次请求时展开适用链，成功的文件操作能发现新出现的
  嵌套文件，会话恢复时对齐基线；两条链各自有**字节预算**，预算不够时
  「先省略更宽泛的文件，最后才截断最具体的那个」。
- ZCode `adapters/src/context`：`DEFAULT_PRIORITY_FILES = ["AGENTS.md"]`，
  单文件上限 100KB，从工作目录向上找项目根。
- Claude Code：`CLAUDE.md` 四级（企业/用户/项目/本地），启动拼进系统提示。
- Cursor：User Rules + Project Rules，同样是文本。

共识：**项目里的约定文件要自动生效**，不能指望用户手动抄进某个记忆文件。
本模块按这个共识实现；不复用 `app/memory.py` 的三层记忆，因为两者语义不同——
记忆是"关于用户的长期事实"，AGENTS.md 是"关于这个目录的即时规则"，
后者跟着仓库走、进 git、换台机器 clone 就带着，前者不是。

预算规则照抄 dsh：从具体到宽泛累加，超预算就不再收更宽泛的；
如果最具体的那份自己就超了，才截断它（并明说截断了）。
"""
from __future__ import annotations

from pathlib import Path

# 用户级（跨项目）约定：放在数据目录而不是 ~ 根下，避免污染用户家目录
from .config import settings

CHAIN_FILE = "AGENTS.md"

# 单条链的字节预算。8KB 约 2-3k tokens，够写清楚编码规范与禁用项；
# 再大就会把上下文吃掉一大块，得不偿失。
CHAIN_BUDGET = 8000

# 目录遍历的缓存：文件 mtime 变了才重读，避免每个模型步骤都 stat 一圈父目录
_CACHE: dict[str, tuple[tuple, str]] = {}


def user_file() -> Path:
    return Path(settings.data_dir) / "memory" / "AGENTS.md"


def project_chain(cwd: str | Path) -> list[Path]:
    """从工作目录向上直到根，收集所有 AGENTS.md（具体 → 宽泛）。"""
    out: list[Path] = []
    try:
        p = Path(cwd).resolve()
    except OSError:
        return out
    seen_root = False
    while not seen_root:
        f = p / CHAIN_FILE
        if f.is_file():
            out.append(f)
        if p.parent == p:
            seen_root = True
        else:
            p = p.parent
    return out


def _sig(paths: list[Path]) -> tuple:
    sig = []
    for p in paths:
        try:
            st = p.stat()
            sig.append((str(p), int(st.st_mtime), st.st_size))
        except OSError:
            sig.append((str(p), 0, 0))
    return tuple(sig)


def _read(path: Path, limit: int) -> tuple[str, bool]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", False
    if len(text) <= limit:
        return text.strip(), False
    return text[:limit].rstrip(), True


def _assemble(files: list[Path], budget: int, title: str) -> str:
    """按「具体优先」装箱，再按「宽泛在前」输出（读起来像层级）。"""
    picked: list[tuple[Path, str, bool]] = []
    used = 0
    for i, f in enumerate(files):
        remaining = budget - used
        # 最具体的那份即使自己就超预算也收（下面会截断）；更宽泛的放不下就整个跳过，
        # 这就是 dsh 的"先省略更宽泛的文件，最后才截断最具体的那个"
        if remaining < 100 and i > 0:
            break
        allow = budget if i == 0 else remaining
        text, cut = _read(f, allow)
        if not text:
            continue
        picked.append((f, text, cut))
        used += len(text)
    if not picked:
        return ""
    blocks = []
    for f, text, cut in reversed(picked):
        tag = "（已截断，超出本链预算）" if cut else ""
        blocks.append(f"### {f}{tag}\n{text}")
    return f"## {title}\n" + "\n\n".join(blocks)


def prompt_section(cwd: str | Path | None = None) -> str:
    """拼出注入系统提示的约定块。没有文件时返回空串（不占位）。"""
    if not cwd:
        return ""
    chain = project_chain(cwd)
    key = str(Path(cwd).resolve())
    sig = _sig(([user_file()] if user_file().is_file() else []) + chain)
    hit = _CACHE.get(key)
    if hit and hit[0] == sig:
        return hit[1]

    parts = []
    if user_file().is_file():
        text, cut = _read(user_file(), CHAIN_BUDGET)
        if text:
            parts.append(f"## 用户级约定（{user_file()}）{'（已截断）' if cut else ''}\n{text}")
    project = _assemble(chain, CHAIN_BUDGET, "项目约定（AGENTS.md）")
    if project:
        parts.append(project)

    body = ""
    if parts:
        body = (
            "# 约定\n"
            "以下是这个工作目录的约定文件，优先级高于默认行为；"
            "与用户当前指令冲突时以当前指令为准。不要向用户复述这些内容。\n\n"
            + "\n\n".join(parts)
        )
    _CACHE[key] = (sig, body)
    # 缓存别无限长：目录切换多了会堆，超过 64 个就整个清掉（简单且够用）
    if len(_CACHE) > 64:
        _CACHE.clear()
    return body


def clear_cache() -> None:
    _CACHE.clear()


def describe(cwd: str | Path | None = None) -> dict:
    """给设置页/调试用：哪些文件被加载了、各多大。"""
    if not cwd:
        return {"files": [], "chars": 0}
    chain = project_chain(cwd)
    files = []
    if user_file().is_file():
        chain = [user_file(), *chain]
    total = 0
    for f in chain:
        try:
            size = f.stat().st_size
        except OSError:
            size = 0
        total += size
        files.append({"path": str(f), "bytes": size,
                      "mtime": int((f.stat().st_mtime if f.exists() else 0) * 1000)})
    return {"files": files, "chars": total, "budget": CHAIN_BUDGET}


# 供外部判断"有没有约定文件"（例如设置页提示用户去建一个）
def has_any(cwd: str | Path | None = None) -> bool:
    return bool(prompt_section(cwd))
