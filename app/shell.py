"""命令执行：受权限守卫约束的 shell 工具。

为什么要有它：
Agent 不能只会读写文件。装依赖、跑测试、git 提交、调用 ffmpeg——这些是真实任务
的主体。没有命令执行，Agent 只能"帮你写代码"，不能"帮你把事做完"。

为什么它必须是最危险的工具：
命令等于任意代码执行。所以它：
1. 风险等级 2，默认每次都要用户授权（见 permissions.py）；
2. 只读模式下直接拒绝，不给绕过审批的机会；
3. 命令文本先过拒绝列表（来自设置，用户可改）；
4. 有超时、有输出上限，超时按进程树杀，不留僵尸；
5. 环境变量过滤掉可能含密钥的项，避免 `env` 把凭据打给模型。

对照 DSH：它的 `bash` / `pwsh` 工具同样接在沙箱与审批之后，Windows 用 restricted
token 限制写入；这里是进程内版本，边界靠"工作目录 + 拒绝列表 + 审批"实现。
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from . import context, settings_store
from .paths import current_cwd

DEFAULT_DENY = "\n".join(
    [
        "rm -rf /",
        "rm -rf /*",
        "format c:",
        "format d:",
        "mkfs",
        ":(){ :|:& };:",
        "shutdown",
        "reboot",
        "diskpart",
        "reg delete hklm",
        "del /f /s /q c:\\",
        "rd /s /q c:\\",
    ]
)


def _denied_by_list(command: str) -> str:
    """返回命中的拒绝规则；空字符串表示放行。大小写不敏感的子串匹配。"""
    raw = str(settings_store.get("perm.denyCommands") or DEFAULT_DENY)
    lowered = command.lower().replace("\r", " ")
    for line in raw.splitlines():
        rule = line.strip().lower()
        if rule and rule in lowered:
            return line.strip()
    return ""


def _env() -> dict[str, str]:
    """继承环境，但去掉明显的密钥项：`env` / `echo $KEY` 不该把凭据交给模型。"""
    secretish = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
    out: dict[str, str] = {}
    for k, v in os.environ.items():
        if any(s in k.upper() for s in secretish):
            continue
        out[k] = v
    out["FW2_AGENT"] = "1"
    return out


def _argv(command: str) -> list[str]:
    """Windows 用 PowerShell（有 ls/cat 别名，且是系统自带），其余用 bash。"""
    if sys.platform == "win32":
        exe = shutil.which("powershell") or shutil.which("pwsh") or "powershell"
        return [exe, "-NoProfile", "-NonInteractive", "-Command", command]
    shell = shutil.which("bash") or "/bin/sh"
    return [shell, "-lc", command]


def run(command: str, timeout: int | None = None) -> dict[str, object]:
    cfg = settings_store.values()
    limit_seconds = int(timeout or cfg["shell.timeout"])
    limit_seconds = max(1, min(limit_seconds, 600))
    cap = int(cfg["shell.maxOutput"])
    cwd = current_cwd()
    Path(cwd).mkdir(parents=True, exist_ok=True)

    hit = _denied_by_list(command)
    if hit:
        return {
            "ok": False,
            "code": "COMMAND_DENIED",
            "error": f"命令命中拒绝规则「{hit}」。如果确实需要，请在设置 → 权限与沙箱里调整拒绝列表。",
            "command": command,
        }

    try:
        proc = subprocess.Popen(
            _argv(command),
            cwd=str(cwd),
            env=_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=(sys.platform != "win32"),
        )
    except OSError as exc:
        return {"ok": False, "code": "SPAWN_FAILED", "error": str(exc), "command": command}

    timed_out = False
    try:
        output, _ = proc.communicate(timeout=limit_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill(proc)
        try:
            output, _ = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            output = ""

    text = (output or "").strip()
    truncated = len(text) > cap
    if truncated:
        text = text[:cap] + f"\n…（输出超过 {cap} 字符，已截断）"
    return {
        "ok": proc.returncode == 0 and not timed_out,
        "code": "TIMEOUT" if timed_out else "OK" if proc.returncode == 0 else "EXIT_NONZERO",
        "exitCode": proc.returncode,
        "timedOut": timed_out,
        "cwd": str(cwd),
        "command": command,
        "output": text or "(无输出)",
        "truncated": truncated,
    }


def _kill(proc: subprocess.Popen) -> None:
    """超时杀进程树：Windows 用 taskkill /T，POSIX 杀进程组。"""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def format_result(result: dict[str, object]) -> str:
    """给模型看的文本：命令 + 退出码 + 工作目录 + 输出（大输出走 spill）。"""
    if not result.get("ok") and result.get("error"):
        return f"{result['error']}"
    head = f"$ {result['command']}\n(cwd={result['cwd']}, exit={result['exitCode']}"
    if result.get("timedOut"):
        head += "，已超时并被终止"
    head += ")"
    body = str(result.get("output") or "")
    return context.spill("shell", f"{head}\n{body}")
