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

from app import db, env_context, events, memory, paths, present, snapshot
from app.agent import stream_events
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


def _run_sync(agent, automation: dict[str, Any], session_id: str, group: dict[str, Any]) -> None:
    """同步跑一轮：帧流同时喂给录音器，保证过程可回看。

    与 /api/chat 走同一套：begin_turn → 流 → 事件落库。定时任务的产物同样进
    产物面板，不然用户只看到一段文字、不知道文件落在哪。
    """
    prompt = automation["prompt"]
    workspace = group["path"]
    turn = events.begin_turn(session_id, prompt)
    recorder = TurnRecorder(session_id, turn["turnId"])
    token = paths.set_cwd(workspace)
    stoken = permissions.set_session(session_id)
    tools.reset_reads()
    ptoken = present.begin()
    mtoken = memory.set_block(memory.compose(session_id, group["id"])["text"])
    # 定时任务同样要有时钟与工作目录：否则模型在无人值守的一轮里
    # 更没机会问"现在几点"，只能拿训练数据里的日期硬套
    etoken = env_context.set_block(env_context.build(workspace))
    before = snapshot.take(workspace)
    status = "ok"
    try:
        stream = stream_events(
            agent,
            [{"role": "user", "parts": [{"type": "text", "text": prompt}]}],
            session_id,
        )
        for frame in translate(stream):
            recorder.feed(frame)
    except Exception as exc:
        status = f"error: {exc}"[:200]
        raise
    finally:
        paths.reset_cwd(token)
        changed = [
            i for i in snapshot.diff(before, snapshot.take(workspace))
            if i["change"] != "delete"
        ]
        recorder.commit(status=status, presented=present.drain(), changed=changed)
        present.reset(ptoken)
        memory.reset_block(mtoken)
        env_context.reset_block(etoken)
        try:
            memory.digest_turn(group, prompt, changed, status)
        except Exception:
            pass


async def execute(agent_factory, automation: dict[str, Any], *, advance: bool = True) -> str:
    # 定时任务没有分组概念，落在默认分组；这样产物面板仍然能找到它的输出
    group = db.ensure_default_group()
    session = db.create_session(
        title=f"[自动化] {automation['name']}",
        workspace=group["path"],
        group_id=group["id"],
    )
    # 无人值守：审批策略固定为 never，高风险动作直接拒绝而不是挂 2 分钟等授权。
    # 需要跑命令的自动化，请在任务里用"立即运行"并手动授权，或把默认模式调到完全访问。
    db.set_session_policy(session["id"], approval="never")
    status = "ok"
    try:
        # 每轮取一次：设置页改过模型/压缩参数时，定时任务也要用新配置
        await asyncio.to_thread(_run_sync, agent_factory(), automation, session["id"], group)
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


async def scheduler_loop(agent_factory, interval: int = 20) -> None:
    while True:
        try:
            for item in db.due_automations(time.time()):
                await execute(agent_factory, item)
        except Exception:
            # 调度器自身异常不应该让服务挂掉
            pass
        await asyncio.sleep(interval)
