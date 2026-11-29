"""定时任务调度：进程内 asyncio 循环 + 后台线程跑 Agent。

为什么不引入 Celery/APScheduler：
- 单进程、50 人规模，一个 20 秒轮询的协程足够；多引入一个 broker 只会增加部署负担。
- 但**调度状态必须落库**（next_run / last_run / last_status），否则重启就丢，
  这也是 ZCode 那类产品把定时任务写进 tasks/cron 表的原因。

执行语义：每次触发**新建一个任务**（会话），标题带 [自动化] 前缀，
用户能在侧栏直接看到这次运行的过程与结论——失败也能点进去看是哪一步错了。
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta
from typing import Any

from app import db
from app.agent import stream_events
from app.config import settings
from api.recorder import TurnRecorder
from api.stream_protocol import translate


def next_run_ts(
    kind: str, at: str | None = None, every_minutes: int | None = None, now: float | None = None
) -> float:
    now = now or time.time()
    if kind == "hourly":
        return now + 3600
    if kind == "interval":
        return now + max(1, int(every_minutes or 30)) * 60

    # daily：本地时区的 HH:MM，已过则顺延到明天
    try:
        hour, minute = (int(x) for x in (at or "09:00").split(":")[:2])
    except ValueError:
        hour, minute = 9, 0
    target = datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
    ts = target.timestamp()
    if ts <= now:
        ts = (target + timedelta(days=1)).timestamp()
    return ts


def _run_sync(agent, automation: dict[str, Any], session_id: str) -> None:
    """同步跑一轮：帧流同时喂给录音器，保证过程可回看。"""
    prompt = automation["prompt"]
    recorder = TurnRecorder(session_id, prompt)
    try:
        stream = stream_events(
            agent,
            [{"role": "user", "parts": [{"type": "text", "text": prompt}]}],
            session_id,
        )
        for frame in translate(stream):
            recorder.feed(frame)
    finally:
        recorder.commit()


async def execute(agent, automation: dict[str, Any], *, advance: bool = True) -> str:
    session = db.create_session(
        title=f"[自动化] {automation['name']}", workspace=settings.workspace
    )
    status = "ok"
    try:
        await asyncio.to_thread(_run_sync, agent, automation, session["id"])
    except Exception as exc:  # 单次失败不能让调度循环退出
        status = f"error: {exc}"[:200]
    if advance:
        next_run = next_run_ts(
            automation["kind"], automation["at"], automation["everyMinutes"]
        )
    else:
        # 手动「立即运行」不改变既定节奏，但要记录这次运行的结果
        next_run = automation["nextRun"] / 1000
    db.mark_automation_run(automation["id"], next_run=next_run, status=status)
    return session["id"]


async def scheduler_loop(agent, interval: int = 20) -> None:
    while True:
        try:
            for item in db.due_automations(time.time()):
                await execute(agent, item)
        except Exception:
            # 调度器自身异常不应该让服务挂掉
            pass
        await asyncio.sleep(interval)
