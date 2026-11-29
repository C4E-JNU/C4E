"""FastAPI 服务：前后端唯一的 HTTP 接缝。

端点：
- POST /api/chat      流式聊天（AI SDK UI Message Stream 协议）
- GET  /api/sessions  会话列表
- GET  /api/status    运行状态（模型、工具数、key 是否就绪、存储）
- GET  /api/files/tree, /api/files/read  工作区文件树与分段读取
- GET  /api/health    健康检查
- GET  /              前端页面（Next.js 独立启动时不用）

生产级要点：
- CORS 白名单（不是 *），对齐 Next.js 的 3000 端口
- 用单例 agent（checkpointer 有状态），不是每请求新建
- StreamingResponse 逐帧 yield，不做缓冲
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from app.agent import build_agent, stream_events
from app.config import settings
from app.tools import TOOLS
from .stream_protocol import translate
from .files import router as files_router

app = FastAPI(title="fastWork-v2 API", version="0.1.0")
app.include_router(files_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# agent 单例：checkpointer 持有会话状态，必须进程级唯一
AGENT = build_agent()
SESSIONS: dict[str, dict] = {}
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


@app.get("/api/sessions")
def sessions():
    return {"sessions": list(SESSIONS.values())}


@app.post("/api/chat")
async def chat(request: Request):
    body = await request.json()
    messages = body.get("messages", [])
    session_id = body.get("id") or body.get("sessionId") or str(uuid.uuid4())

    if session_id not in SESSIONS:
        SESSIONS[session_id] = {
            "id": session_id,
            "title": _first_text(messages)[:40] or "新会话",
            "created": time.time(),
        }
    USAGE["requests"] += 1

    async def agen():
        # 统计工具调用次数：在翻译后的帧上扫一遍
        async for sse_frame in _async_frames(messages, session_id):
            if '"tool-input-available"' in sse_frame:
                USAGE["tool_calls"] += 1
            yield sse_frame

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
