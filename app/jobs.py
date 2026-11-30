"""后台任务注册表：对照 dsh `packages/jobs` 的三件套 + ZCode 的 run_in_background。

主流做法（源码核对）：
- dsh：`job_list` / `job_output` / `job_kill` 三个工具共用一个 job registry，
  bash 工具有 `run_in_background` 参数（packages/shell/tool-bash/）；
- ZCode：Bash 同样有 run_in_background，配 TaskOutput / TaskStop 控制工具
  （apps/zcode-cli/packages/core/src/tool/handlers/）。
- Claude Code 同款：run_in_background + BashOutput/KillShell。

为什么必须有：起 dev server、跑长测试、等构建——前台 shell_run 会一直阻塞到
超时被杀，长任务根本做不完。后台 job 让模型"先启动、边干活边看日志、做完收尾"。

实现要点：
- 输出由单独的读线程持续收进内存环（进程不退出也要能看到增量日志）；
- job 不跨进程重启存活（与 dsh terminal 一致：会话不跨重启）；
- job_kill 走 shell._kill 的进程树杀法，不留孤儿；
- 命令同样过拒绝列表与权限审批（审批发生在 shell_run 工具层）。
"""
from __future__ import annotations

import collections
import subprocess
import sys
import threading
import time
import uuid

from .paths import current_cwd
from .shell import _argv, _denied_by_list, _env, _kill

# 每个 job 最多留这么多行输出（超出丢最旧的）——模型看的是 tail，全量没必要
_LINE_CAP = 800
_CHAR_CAP = 120_000


class _Job:
    def __init__(self, job_id: str, command: str) -> None:
        self.id = job_id
        self.command = command
        self.started = time.time()
        self.lines: collections.deque[str] = collections.deque(maxlen=_LINE_CAP)
        self.total_chars = 0
        self.proc: subprocess.Popen | None = None
        self.done = False
        self.exit_code: int | None = None
        self.killed = False


_JOBS: dict[str, _Job] = {}
_LOCK = threading.Lock()
_SEQ = 0


def _reader(job: _Job) -> None:
    """后台线程：把子进程输出持续收进内存。进程结束登记退出码。"""
    proc = job.proc
    assert proc is not None and proc.stdout is not None
    for raw in iter(proc.stdout.readline, ""):
        line = raw.rstrip("\r\n")
        job.lines.append(line)
        job.total_chars += len(line)
        if job.total_chars > _CHAR_CAP:
            # 超限后丢弃最旧的一半，保住新输出（对齐 dsh spill 的"留尾部"精神）
            drop = len(job.lines) // 2
            for _ in range(drop):
                if job.lines:
                    job.lines.popleft()
            job.total_chars = sum(len(x) for x in job.lines)
    job.exit_code = proc.wait()
    job.done = True


def start(command: str) -> dict[str, object]:
    """启动后台 job。返回给模型看的文本由工具层包装。"""
    cwd = current_cwd()
    import pathlib

    pathlib.Path(cwd).mkdir(parents=True, exist_ok=True)
    hit = _denied_by_list(command)
    if hit:
        return {"ok": False, "error": f"命令命中拒绝规则「{hit}」。", "command": command}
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
            bufsize=1,
            # 后台任务不设 start_new_session：job_kill 用 taskkill /T 按树杀
        )
    except OSError as exc:
        return {"ok": False, "error": str(exc), "command": command}

    global _SEQ
    with _LOCK:
        _SEQ += 1
        job = _Job(f"job_{_SEQ:03d}", command)
        job.proc = proc
        _JOBS[job.id] = job
        # 顺手回收已结束的老 job 的输出引用？不——保留列表供 job_list 查询，直到重启
    threading.Thread(target=_reader, args=(job,), daemon=True).start()
    return {"ok": True, "id": job.id, "pid": proc.pid, "command": command}


def get(job_id: str) -> _Job | None:
    with _LOCK:
        return _JOBS.get(job_id)


def list_jobs() -> list[dict[str, object]]:
    with _LOCK:
        jobs = list(_JOBS.values())
    out = []
    for j in jobs:
        out.append(
            {
                "id": j.id,
                "command": j.command,
                "done": j.done,
                "killed": j.killed,
                "exitCode": j.exit_code,
                "seconds": round(time.time() - j.started, 1),
                "lines": len(j.lines),
            }
        )
    return out


def output(job_id: str, tail: int = 80) -> dict[str, object]:
    job = get(job_id)
    if job is None:
        return {"ok": False, "error": f"没有这个任务：{job_id}"}
    lines = list(job.lines)
    shown = lines[-tail:]
    status = "运行中" if not job.done else ("已终止" if job.killed else f"已结束 exit={job.exit_code}")
    return {
        "ok": True,
        "id": job.id,
        "status": status,
        "done": job.done,
        "exitCode": job.exit_code,
        "totalLines": len(lines),
        "output": "\n".join(shown) or "(暂无输出)",
    }


def kill(job_id: str) -> dict[str, object]:
    job = get(job_id)
    if job is None:
        return {"ok": False, "error": f"没有这个任务：{job_id}"}
    if job.done:
        return {"ok": True, "result": f"{job.id} 已经结束（exit={job.exit_code}），无需终止"}
    job.killed = True
    proc = job.proc
    if proc is not None:
        _kill(proc)
    return {"ok": True, "result": f"已终止 {job.id}"}


def sweep() -> None:
    """清理已结束超过 1 小时的 job 条目（输出已进事件日志，不留引用）。"""
    now = time.time()
    with _LOCK:
        for jid in [jid for jid, j in _JOBS.items() if j.done and now - j.started > 3600]:
            _JOBS.pop(jid, None)


def platform_note() -> str:  # pragma: no cover - 仅文档用途
    return "windows" if sys.platform == "win32" else "posix"
