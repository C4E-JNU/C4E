"""FastAPI 服务：前后端唯一的 HTTP 接缝。

端点：
- POST   /api/chat                     流式聊天（AI SDK UI Message Stream 协议）
- GET    /api/sessions                 会话列表（archived / q 过滤）
- POST   /api/sessions                 新建任务
- PATCH  /api/sessions/{id}            改名 / 置顶 / 归档
- DELETE /api/sessions/{id}            软删除
- POST   /api/sessions/{id}/restore    恢复
- GET    /api/sessions/{id}/messages   历史消息（刷新后可还原工具过程）
- GET    /api/status                   运行状态
- GET    /api/settings / PUT           服务端设置
- GET    /api/files/*                  工作区文件树 / 读取 / 产物
- GET    /api/health                   健康检查

生产级要点：
- CORS 白名单（不是 *），对齐 Next.js 的 3000 端口
- agent 单例（checkpointer 有状态），不是每请求新建
- StreamingResponse 逐帧 yield，不做缓冲；同一帧流双写库（录音器）
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from app import db
from app.agent import build_agent, stream_events
from app.config import settings
from app.scheduler import execute as run_automation, next_run_ts, scheduler_loop
from app.tools import TOOLS
from .recorder import TurnRecorder
from .stream_protocol import translate
from .files import router as files_router

db.init_db()

# agent 单例：checkpointer 持有会话状态，必须进程级唯一
AGENT = build_agent()


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(scheduler_loop(AGENT))
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="fastWork-v2 API", version="0.2.0", lifespan=lifespan)
app.include_router(files_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

USAGE: dict[str, int] = {"requests": 0, "tool_calls": 0}


@app.get("/api/health")
def health():
    return {"ok": True, "ts": time.time()}


@app.get("/api/status")
def status():
    return {
        "model": settings.model,
        "ready": bool(settings.deepseek_api_key),
        "storage": f"sqlite://{settings.sqlite_path}",
        "tools": [t.name for t in TOOLS],
        "usage": USAGE,
    }


# ---------------- 会话 ----------------

@app.get("/api/sessions")
def sessions(archived: int = 0, q: str | None = None):
    return {"sessions": db.list_sessions(archived=bool(archived), q=q)}


@app.post("/api/sessions")
async def create_session(request: Request):
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    return db.create_session(
        title=body.get("title") or "新任务",
        workspace=body.get("workspace") or settings.workspace,
    )


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str):
    row = db.get_session(session_id)
    if not row:
        raise HTTPException(status_code=404, detail="session not found")
    return row


@app.patch("/api/sessions/{session_id}")
async def patch_session(session_id: str, request: Request):
    body = await request.json()
    row = db.update_session(
        session_id,
        title=body.get("title"),
        pinned=body.get("pinned"),
        archived=body.get("archived"),
    )
    if not row:
        raise HTTPException(status_code=404, detail="session not found")
    return row


@app.delete("/api/sessions/{session_id}")
def delete_session(session_id: str):
    db.delete_session(session_id)
    return {"ok": True}


@app.post("/api/sessions/{session_id}/restore")
def restore_session(session_id: str):
    row = db.restore_session(session_id)
    if not row:
        raise HTTPException(status_code=404, detail="session not found")
    return row


@app.get("/api/sessions/{session_id}/messages")
def session_messages(session_id: str):
    return {"messages": db.list_messages(session_id)}


# ---------------- 设置 ----------------

@app.get("/api/settings")
def get_settings():
    return {"settings": db.load_settings()}


@app.put("/api/settings")
async def put_settings(request: Request):
    body = await request.json()
    values = body.get("settings") if isinstance(body.get("settings"), dict) else body
    return {"settings": db.save_settings(values or {})}


# ---------------- 自动化（定时任务） ----------------

@app.get("/api/automations")
def list_automations():
    return {"automations": db.list_automations()}


@app.post("/api/automations")
async def create_automation(request: Request):
    body = await request.json()
    name = (body.get("name") or "").strip() or "未命名自动化"
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt is required")
    kind = body.get("kind") or "daily"
    at = (body.get("at") or "09:00") if kind == "daily" else None
    every = int(body.get("everyMinutes") or 30)
    return db.create_automation(
        name=name,
        prompt=prompt,
        kind=kind,
        at=at,
        every_minutes=every if kind == "interval" else None,
        next_run=next_run_ts(kind, at, every),
    )


@app.patch("/api/automations/{automation_id}")
async def patch_automation(automation_id: str, request: Request):
    body = await request.json()
    cur = db.get_automation(automation_id)
    if not cur:
        raise HTTPException(status_code=404, detail="automation not found")

    kind = body.get("kind", cur["kind"])
    at = body.get("at", cur["at"]) if kind == "daily" else None
    every = body.get("everyMinutes", cur["everyMinutes"])
    next_run = None
    if any(k in body for k in ("kind", "at", "everyMinutes", "enabled")):
        next_run = next_run_ts(kind, at, every)

    return db.update_automation(
        automation_id,
        name=body.get("name"),
        prompt=body.get("prompt"),
        kind=body.get("kind"),
        at=at,
        every_minutes=every,
        enabled=body.get("enabled"),
        next_run=next_run,
    )


@app.delete("/api/automations/{automation_id}")
def remove_automation(automation_id: str):
    db.delete_automation(automation_id)
    return {"ok": True}


@app.post("/api/automations/{automation_id}/run")
async def run_automation_now(automation_id: str):
    item = db.get_automation(automation_id)
    if not item:
        raise HTTPException(status_code=404, detail="automation not found")
    # 后台跑，立刻返回：一次自动化可能要跑几十秒，不该阻塞请求
    asyncio.create_task(run_automation(AGENT, item, advance=False))
    return {"ok": True}


# ---------------- 聊天 ----------------

@app.post("/api/chat")
async def chat(request: Request):
    body = await request.json()
    messages = body.get("messages", [])
    session_id = body.get("id") or body.get("sessionId") or str(uuid.uuid4())
    user_text = _first_text(messages)

    if not db.get_session(session_id):
        db.create_session(title=user_text[:40] or "新任务", workspace=settings.workspace)
    USAGE["requests"] += 1

    async def agen():
        recorder = TurnRecorder(session_id, user_text)
        try:
            async for sse_frame in _async_frames(messages, session_id):
                if '"tool-input-available"' in sse_frame:
                    USAGE["tool_calls"] += 1
                recorder.feed(sse_frame)
                yield sse_frame
        finally:
            recorder.commit()

    return StreamingResponse(
        agen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "x-vercel-ai-ui-message-stream": "v1",
        },
    )


async def _async_frames(messages: list[dict], session_id: str):
    """把同步的 LangGraph 流包成异步生成器，避免在事件循环里阻塞。

    生产环境应改用 agent.astream()（真异步）；这里用线程池桥接，
    保证 demo 在单进程 uvicorn 下也能流式输出而不卡住其他请求。
    """
    import asyncio

    loop = asyncio.get_running_loop()
    q: asyncio.Queue[str | None] = asyncio.Queue()

    def pump():
        try:
            # 只传本轮新消息：历史由 checkpointer 按 thread_id 自动恢复，
            # 全量重传会导致消息重复——这是多轮 Agent 最常见的坑。
            raw = stream_events(AGENT, messages[-1:], session_id)
            for frame in translate(raw):
                loop.call_soon_threadsafe(q.put_nowait, frame)
        except Exception as exc:
            err = json.dumps({"type": "error", "errorText": str(exc)}, ensure_ascii=False)
            loop.call_soon_threadsafe(q.put_nowait, f"data: {err}\n\n")
        finally:
            loop.call_soon_threadsafe(q.put_nowait, None)

    asyncio.create_task(asyncio.to_thread(pump))
    while True:
        item = await q.get()
        if item is None:
            break
        yield item


def _first_text(messages: list[dict]) -> str:
    for m in messages:
        if m.get("role") != "user":
            continue
        for p in m.get("parts", []):
            if isinstance(p, dict) and p.get("type") == "text":
                return p.get("text", "")
    return ""


@app.exception_handler(Exception)
async def on_error(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"error": str(exc)})
