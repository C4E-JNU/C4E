"""运行时环境上下文：当前时间、工作目录、git 状态。

主流对照（决定注入什么、注入多勤）
----------------------------------
- dsh `packages/context/time-context`：注入「当前时间 + 浏览器时区 + 距上一条
  模型可见消息过了多久」，默认 10 分钟最小间隔（`refreshIntervalMs` 可设 0 每步注入）。
- ZCode `adapters/src/context`：`EnvInfo`（系统/架构）+ `GitContext`（分支、工作区
  状态、最近提交）+ `ProjectContext`（项目类型、包管理器），还带 `formatLocalIsoDate`。
- 共识：**模型要有钟、要知道自己在哪个目录**。否则「今天几号」「最近三个月」
  「把这些改到当前分支」这类话只能靠训练数据猜，或者先花两三步去探路。

我们的取舍
----------
- 一轮只算一次（ContextVar 复用），不每步重算：时间每步都在变会让系统提示
  跟着变，前缀缓存全失效，白花钱。dsh 的最小间隔也是同一个理由。
- git 状态只取「分支 + 有无未提交改动 + 改动文件数」，不贴 diff：贴 diff 会
  把宝贵的上下文吃掉，模型要看细节会自己 `git diff`。
- 命令一律不走 shell（`subprocess` 直接调用 + 超时），失败静默降级：环境信息
  是锦上添花，绝不能因为它让一轮对话起不来。
"""
from __future__ import annotations

import subprocess
from contextvars import ContextVar, Token
from datetime import datetime
from pathlib import Path

# 本轮的环境块：由 chat 入口在一轮开始时算一次，之后每步模型调用直接读
_block: ContextVar[str] = ContextVar("fw2_env_block", default="")

_WEEK = "一二三四五六日"


def _git(cwd: Path) -> str | None:
    """分支 + 脏工作区概况。非仓库或没有 git 可执行时返回 None。"""
    def run(args: list[str]) -> str:
        try:
            out = subprocess.run(
                ["git", "-C", str(cwd), *args],
                capture_output=True, text=True, timeout=3,
                encoding="utf-8", errors="replace",
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        # 只去尾部换行，不能 strip()：porcelain 每行是 "XY 路径"，
        # 首行的前导空格被 strip 掉后，按 3 个字符切路径就会切错（会得到 "pi/main.py"）
        return out.stdout.rstrip("\r\n") if out.returncode == 0 else ""

    # rev-parse 在「还没有任何提交」的新仓库上会失败（HEAD 未指向任何 commit），
    # 这时用 symbolic-ref 拿未出生的分支名。少了这条，刚 git init 的项目就没有环境信息。
    branch = run(["rev-parse", "--abbrev-ref", "HEAD"]) or run(["symbolic-ref", "--short", "HEAD"])
    if not branch:
        return None
    porcelain = run(["status", "--porcelain"])
    if not porcelain:
        return f"git 分支 {branch}，工作区干净"
    lines = [ln for ln in porcelain.splitlines() if ln.strip()]
    # 只报数量与前几个文件名：模型需要的是"有没有脏、脏了几个"
    names = [ln[3:] for ln in lines[:5] if len(ln) > 3]
    more = f" 等 {len(lines)} 个" if len(lines) > 5 else ""
    return f"git 分支 {branch}，有 {len(lines)} 个未提交改动（{'、'.join(names)}{more}）"


def build(cwd: str | Path | None = None, elapsed_min: int | None = None) -> str:
    """拼出环境块。elapsed_min 是距上一条用户消息的分钟数（可选）。"""
    now = datetime.now().astimezone()
    tz = now.strftime("%z")
    tz = f"UTC{tz[:3]}:{tz[3:]}" if tz else "本地时区"
    head = (
        f"现在是 {now.strftime('%Y年%m月%d日')} 星期{_WEEK[now.weekday()]} "
        f"{now.strftime('%H:%M')}（{tz}）。"
    )
    if elapsed_min is not None and elapsed_min >= 1:
        if elapsed_min < 60:
            head += f"距上一条消息约 {elapsed_min} 分钟。"
        else:
            head += f"距上一条消息约 {elapsed_min // 60} 小时。"
    head += "说到「今天」「最近」时以这个时间为准，不要用训练数据里的日期。"

    lines = ["## 运行环境", head]
    if cwd:
        root = Path(cwd)
        lines.append(f"当前工作目录：{root}（文件工具的相对路径都相对它解析）")
        git = _git(root)
        if git:
            lines.append(git)
    return "\n".join(lines)


def set_block(text: str) -> Token:
    return _block.set(text)


def current_block() -> str:
    return _block.get()


def reset_block(token: Token) -> None:
    _block.reset(token)
