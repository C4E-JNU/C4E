"""FastAPI 服务：前后端唯一的 HTTP 接缝。

端点：
- POST   /api/chat                     流式聊天（AI SDK UI Message Stream 协议）
- GET    /api/sessions                 会话列表（archived / q 过滤，带 running 标记）
- POST   /api/sessions                 新建任务（必须落在一个分组里）
- PATCH  /api/sessions/{id}            改名 / 置顶 / 归档（运行中需 force）/ 移动分组
- DELETE /api/sessions/{id}            软删除
- POST   /api/sessions/{id}/restore    恢复
- GET    /api/sessions/{id}/messages   历史消息（从事件日志派生）
- GET    /api/sessions/{id}/events     事件增量（?since=lastSeq，断点续传）
- GET    /api/sessions/{id}/deliverables  本轮产出物（present 声明 + 轮次 diff）
- GET    /api/sessions/{id}/context    上下文占用、轮次、落盘文件
- GET    /api/tools                    工具注册表（含渲染意图）
- GET    /api/groups                   分组列表（含任务数、绑定目录）
- POST   /api/groups                   新建分组（不选目录就建在默认工作区下）
- PATCH  /api/groups/{id}              改名 / 改绑定目录 / 置顶
- DELETE /api/groups/{id}              移除分组（任务退回未分组）
- GET    /api/fs/dirs                  本机目录浏览（新建分组时挑文件夹）
- GET    /api/status                   运行状态（含数据自洽检查）
- GET    /api/settings / PUT           服务端设置
- GET    /api/mcp / POST reload        MCP 服务器状态与重连
- GET    /api/files/*                  分组目录文件树 / 读取 / 产物 / 原始字节
- GET    /api/health                   健康检查

生产级要点：
- CORS 白名单（不是 *），对齐 Next.js 的 3000 端口
- agent 单例（checkpointer 有状态），不是每请求新建
- StreamingResponse 逐帧 yield，不做缓冲；同一帧流落成事件日志
- 每轮对话把 cwd 切到会话所属分组：工具读写的是这个分组的目录，不是进程根
- 归档前检查 running_turns：正在跑的轮次不允许静默归档
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import string
import subprocess
import sys
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app import checkpoints, context as ctx_util, hooks
from app import db, events, media, memory, ocr, paths, present, permissions, search, snapshot, web
from app import agents_store, auth, custom_tools, mcp, settings_store, skills, subagent, workflows
from app import providers
from app import compact, docgraph, env_context, instructions, provider_errors
from app.agent import get_agent, last_finish_reason, rebuild_thread_from_events, reset_finish_reason, stream_events
from app import library, tunnel
from app.config import settings
from app.scheduler import execute as run_automation, next_run_ts, scheduler_loop
from app import tools as tools_module
from app.tools import describe_tools
from .recorder import TurnRecorder
from .stream_protocol import translate
from .files import router as files_router

db.init_db()
# 服务重启后残留的"运行中"记录：超过 6 小时一律视为僵尸
db.clear_stale_running()


def _mcp_boot() -> None:
    """在后台线程里拉起 MCP 服务器：连不上只影响它自己，不拖慢启动。"""
    try:
        mcp.manager.ensure()
    except Exception:  # noqa: BLE001 - 启动期任何异常都不该让服务起不来
        pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 传工厂而不是实例：设置页改了模型/压缩参数，调度器下一轮也要用新配置
    task = asyncio.create_task(scheduler_loop(get_agent))
    boot = asyncio.create_task(asyncio.to_thread(_mcp_boot))
    try:
        yield
    finally:
        task.cancel()
        boot.cancel()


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
    values = settings_store.values()
    return {
        "model": f"deepseek:{values['model.name']}",
        "ready": bool(settings.deepseek_api_key),
        "storage": f"sqlite://{settings.sqlite_path}",
        # 与 /api/tools 同源（含 task 与 MCP 工具）：两处数字对不上会被当成 bug
        "tools": [t["name"] for t in describe_tools()],
        "toolSpecs": describe_tools(),
        "contextBudget": values["ctx.budget"],
        "runtime": values,
        "usage": USAGE,
        "running": len(db.running_sessions()),
        # 数据自洽：分组存在但 workspace 对不上的会话必须是 0 条
        "integrity": db.audit_membership(),
        "permissions": {
            "mode": values["perm.mode"],
            "approval": values["perm.approval"],
            "presets": permissions.PRESETS,
            "pending": len(permissions.pending()),
        },
        "web": web.describe(),
        "mcp": mcp.manager.status(),
        # 前端是否由本进程托管：桌面端与单容器靠它为 true
        "ui": _static_ready(),
    }


@app.get("/api/tools")
def tools_index():
    """工具注册表：前端按 intent 分发卡片，不再硬编码工具名表。

    自定义工具（custom__*）与 MCP 工具一起平铺；被关掉的工具仍然出现在这里
    （界面要能把它们画成"已关闭"），但不会进模型的工具表。
    """
    return {
        "tools": [*describe_tools(), *custom_tools.describe_custom()],
        "disabled": sorted(custom_tools.disabled()),
        "custom": custom_tools.list_custom(),
    }


# ---------------- 工具与技能的"自由度"接口 ----------------
#
# 主流核对：dsh / ZCode 的工具与技能都是代码/文件注册，界面上只能看不能改。
# 这里的增删改是用户明确要求的特化（2026-12-01），落盘仍然是最朴素的
# 文件（data/tools/*.json、技能目录的 SKILL.md），手改文件同样生效。

@app.get("/api/tools/manage")
def tools_manage():
    return {
        "disabled": sorted(custom_tools.disabled()),
        "custom": custom_tools.list_custom(),
        "customDir": str(custom_tools.dir_()),
        "risks": "自定义工具按风险 2 处理（每次调用都要审批）",
    }


@app.post("/api/tools/disabled")
async def tools_disable(request: Request):
    body = await request.json()
    names = body.get("names")
    if not isinstance(names, list):
        raise HTTPException(status_code=400, detail="names 必须是数组")
    return {"disabled": sorted(custom_tools.set_disabled(names))}


@app.post("/api/tools/custom")
async def tools_custom_save(request: Request):
    body = await request.json()
    try:
        item = custom_tools.save(body)
    except custom_tools.ToolError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"tool": item, "tools": custom_tools.list_custom()}


@app.delete("/api/tools/custom/{name}")
def tools_custom_delete(name: str):
    try:
        ok = custom_tools.delete(name)
    except custom_tools.ToolError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": ok, "tools": custom_tools.list_custom()}


@app.get("/api/skills")
def skills_list():
    items = skills.list_skills()
    return {
        "skills": [
            {
                "name": i["name"],
                "description": i["description"],
                "scope": i["scope"],
                "path": i["path"],
                "size": len(i.get("body") or ""),
            }
            for i in items
        ],
        "scopes": [
            {"id": "workspace", "label": "当前工作区", "dir": str(paths.workspace_root() / ".c4e" / "skills")},
            {"id": "global", "label": "全局（所有分组）", "dir": str(Path(settings.sqlite_path).parent / "skills")},
        ],
    }


@app.get("/api/skills/one")
def skills_read(name: str, scope: str | None = None):
    for i in skills.list_skills():
        if i["name"] == name and (not scope or i["scope"] == scope):
            return {"skill": i}
    raise HTTPException(status_code=404, detail="没有这个技能")


@app.put("/api/skills")
async def skills_save(request: Request):
    body = await request.json()
    try:
        item = skills.save_skill(
            str(body.get("name") or ""),
            str(body.get("description") or ""),
            str(body.get("body") or ""),
            str(body.get("scope") or "global"),
            body.get("previous") or None,
        )
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"skill": item, "skills": skills.list_skills()}


@app.delete("/api/skills")
def skills_delete(name: str, scope: str = "global"):
    try:
        ok = skills.delete_skill(name, scope)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": ok, "skills": skills.list_skills()}


# ---------------- 分组（= 项目文件夹） ----------------

def _pick_group(group_id: str | None) -> dict[str, Any]:
    """拿到一个真实存在的分组；没传就落到默认分组（仅内部调用会走这条）。"""
    if group_id:
        group = db.get_group(group_id)
        if not group:
            raise HTTPException(status_code=404, detail="group not found")
        return group
    return db.ensure_default_group()


@app.get("/api/groups")
def list_groups():
    return {"groups": db.list_groups(), "root": str(paths.workspace_root())}


@app.post("/api/groups")
async def create_group(request: Request):
    body = await request.json()
    name = (body.get("name") or "").strip()
    if not name:
        # 产品规则：新建任务必须先命名分组，空名不允许
        raise HTTPException(status_code=400, detail="分组名称不能为空")

    raw_path = (body.get("path") or "").strip()
    if raw_path:
        # 用户自己挑的文件夹：可能是任意位置，建分组时一并确保存在
        folder = paths.ensure_dir(raw_path)
    else:
        # 不选文件夹：默认工作区下建同名目录
        folder = paths.ensure_dir(paths.default_group_path(name))

    if db.find_group_by_path(str(folder)):
        raise HTTPException(status_code=409, detail="这个文件夹已经属于另一个分组")

    return db.create_group(name=name, path=str(folder), color=body.get("color") or "gray")


@app.patch("/api/groups/{group_id}")
async def patch_group(group_id: str, request: Request):
    body = await request.json()
    if not db.get_group(group_id):
        raise HTTPException(status_code=404, detail="group not found")

    new_path = body.get("path")
    if isinstance(new_path, str) and new_path.strip():
        new_path = str(paths.ensure_dir(new_path.strip()))
    else:
        new_path = None

    # 改名不动磁盘：重命名一个分组不该顺手搬用户的文件（主流工具都不这么干）
    return db.update_group(
        group_id,
        name=body.get("name"),
        path=new_path,
        color=body.get("color"),
        pinned=body.get("pinned"),
    )


@app.delete("/api/groups/{group_id}")
def remove_group(group_id: str):
    if not db.get_group(group_id):
        raise HTTPException(status_code=404, detail="group not found")
    return {"ok": True, "movedTasks": db.delete_group(group_id)}


@app.post("/api/groups/{group_id}/open")
def open_group_folder(group_id: str):
    """在系统文件管理器里打开分组目录。

    路径来自库里的分组行，不是前端传来的字符串；用参数数组调用，不走 shell。
    容器/无桌面环境下返回 ok=false，前端退化成显示路径。
    """
    group = db.get_group(group_id)
    if not group:
        raise HTTPException(status_code=404, detail="group not found")
    folder = Path(group["path"])
    if not folder.is_dir():
        return {"ok": False, "path": str(folder), "error": "文件夹不存在"}
    try:
        if sys.platform == "win32":
            os.startfile(str(folder))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
        return {"ok": True, "path": str(folder)}
    except Exception as exc:
        return {"ok": False, "path": str(folder), "error": str(exc)}


@app.get("/api/fs/dirs")
def list_dirs(path: str = ""):
    """本机目录浏览：新建分组时挑文件夹用。

    只读列目录、不递归，作为 Web 端没有原生目录选择器的替代方案。
    """
    try:
        base = Path(path).expanduser() if path else paths.workspace_root()
        base = base.resolve()
        dirs = []
        for p in sorted(base.iterdir(), key=lambda x: x.name.lower()):
            if p.is_dir() and not p.name.startswith("."):
                dirs.append({"name": p.name, "path": str(p)})
        drives = []
        if not path:
            drives = [f"{d}:\\" for d in string.ascii_uppercase if Path(f"{d}:\\").exists()]
        return {
            "path": str(base),
            "parent": str(base.parent) if base.parent != base else "",
            "items": dirs[:200],
            "drives": drives,
        }
    except Exception as exc:
        return {"path": path, "items": [], "error": str(exc)}


# ---------------- 自定义子智能体 ----------------

def _group_path(group_id: str | None) -> str | None:
    """代理的作用域目录：传了分组就给项目级路径，否则只有用户级。"""
    if not group_id:
        return None
    group = db.get_group(group_id)
    if not group:
        raise HTTPException(status_code=404, detail="group not found")
    return group["path"]


@app.get("/api/agents")
def list_agents(groupId: str | None = None):
    """子智能体清单：内置 + 用户级 + 当前分组的项目级（同名覆盖）。

    返回 colors / dirs 是为了让设置页能画色板、并告诉用户文件到底写在哪，
    而不是把路径硬编码在前端。
    """
    group_path = _group_path(groupId)
    return {
        "agents": agents_store.list_agents(group_path),
        "colors": agents_store.COLORS,
        "dirs": {
            "user": str(agents_store.user_dir()),
            "project": str(agents_store.project_dir(group_path)) if group_path else "",
        },
    }


@app.post("/api/agents")
async def create_agent(request: Request):
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    try:
        saved = agents_store.save_agent(body, _group_path(body.get("groupId")))
    except agents_store.AgentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"agent": saved}


@app.put("/api/agents/{name}")
async def update_agent(name: str, request: Request):
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    body.setdefault("previousName", name)
    try:
        saved = agents_store.save_agent(body, _group_path(body.get("groupId")))
    except agents_store.AgentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"agent": saved}


@app.delete("/api/agents/{name}")
def delete_agent(name: str, scope: str = "user", groupId: str | None = None):
    try:
        removed = agents_store.delete_agent(name, scope, _group_path(groupId))
    except agents_store.AgentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "removed": removed}


# ---------------- 账户 ----------------
#
# 主流核对：ZCode 有 OAuth 登录（订阅与云能力），但本地 Agent 不登录也能用；DSH 没有
# 账号概念。所以这里是"身份 + 本机多用户"，默认不拦截请求，`auth.required` 打开后
# 才要求登录——把本地工具变成必须注册才能打开，是主流里没有的倒退。

COOKIE = "c4e_token"
# 免登录白名单：登录页自己要能读状态、能注册登录
PUBLIC_API = {
    "/api/auth/state",
    "/api/auth/login",
    "/api/auth/register",
    "/api/auth/logout",
    # 应急解锁：自己按回环地址校验，必须在门禁之外，否则锁死时连它都进不去
    "/api/auth/unlock",
}
PUBLIC_PREFIX = ("/api/health", "/docs", "/openapi.json", "/redoc")


def _token(request: Request) -> str | None:
    """令牌来源：优先 Authorization: Bearer（脚本/测试用），其次 HttpOnly Cookie。

    为什么还要 Cookie：前端有几十处 fetch，统一加 header 就得改每一处；
    Cookie 同源自动携带，登录一次全局生效，也不会被 XSS 读到（HttpOnly）。
    """
    raw = request.headers.get("authorization") or ""
    if raw.lower().startswith("bearer "):
        return raw[7:].strip() or None
    return request.cookies.get(COOKIE)


def _me(request: Request) -> dict[str, Any] | None:
    return auth.user_of(_token(request))


def _set_cookie(resp: JSONResponse, token: str) -> JSONResponse:
    resp.set_cookie(
        COOKIE,
        token,
        max_age=auth.TOKEN_TTL,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return resp


@app.middleware("http")
async def auth_gate(request: Request, call_next):
    """只在开启 `auth.required` 时生效；关着时这一层等于不存在。"""
    path = request.url.path
    if not path.startswith("/api/") or path in PUBLIC_API or path.startswith(PUBLIC_PREFIX):
        return await call_next(request)
    try:
        required = bool(settings_store.values().get("auth.required"))
    except Exception:  # noqa: BLE001 - 设置读不出来时不能把整个站锁死
        required = False
    if not required:
        return await call_next(request)
    if _me(request):
        return await call_next(request)
    return JSONResponse({"detail": "需要登录", "needLogin": True}, status_code=401)


@app.get("/api/auth/state")
def auth_state(request: Request):
    """登录页与头像菜单的唯一数据源：有没有账户、我是谁、是否强制登录。"""
    try:
        users = auth.list_users()
        need = bool(settings_store.values().get("auth.required"))
    except Exception as exc:  # noqa: BLE001
        return {"users": [], "me": None, "required": False, "error": str(exc)}
    me = _me(request)
    return {
        "users": [{"name": u["name"], "display": u["display"], "avatar": u["avatar"]} for u in users],
        "count": len(users),
        "me": me,
        "required": need,
        # 还没有任何账户：前端显示"创建第一个账户"而不是"登录"
        "firstRun": len(users) == 0,
    }


@app.post("/api/auth/register")
async def auth_register(request: Request):
    body = await request.json()
    try:
        user, token = auth.register(
            str(body.get("name") or ""),
            str(body.get("password") or ""),
            str(body.get("display") or ""),
        )
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _set_cookie(JSONResponse({"user": user}), token)


@app.post("/api/auth/unlock")
def auth_unlock(request: Request):
    """本机应急解锁：关掉"必须登录"。

    为什么需要它：一旦打开强制登录又没有有效会话（清了 Cookie、换了浏览器），
    设置接口自己也被 401 拦住，就把自己永久锁在门外了。主流做法是留一个本地
    后门（CLI / localhost 免鉴权），这里照同样的思路，但只允许本机回环地址，
    而且只能关不能开——远程访问者不可能用它提权。
    """
    host = (request.client.host if request.client else "") or ""
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(status_code=403, detail="只允许本机操作")
    settings_store.update({"auth.required": False})
    return {"ok": True, "required": False}


@app.post("/api/auth/login")
async def auth_login(request: Request):
    body = await request.json()
    try:
        user, token = auth.login(str(body.get("name") or ""), str(body.get("password") or ""))
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _set_cookie(JSONResponse({"user": user}), token)


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    auth.logout(_token(request))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


@app.post("/api/auth/profile")
async def auth_profile(request: Request):
    me = _me(request)
    if not me:
        raise HTTPException(status_code=401, detail="需要登录")
    body = await request.json()
    try:
        user = auth.update(
            me["id"],
            display=body.get("display"),
            avatar=body.get("avatar"),
            pwd=body.get("password"),
            old_pwd=body.get("oldPassword"),
        )
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"user": user}


# ---------------- 会话 ----------------

@app.get("/api/sessions")
def sessions(archived: int = 0, q: str | None = None):
    items = db.list_sessions(archived=bool(archived), q=q)
    running = db.running_sessions()
    for s in items:
        info = running.get(s["id"])
        s["running"] = info is not None
        if info:
            s["runningSince"] = info["startedAt"]
    return {"sessions": items}


@app.post("/api/sessions")
async def create_session(request: Request):
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    group = _pick_group(body.get("groupId"))
    return db.create_session(
        title=body.get("title") or "新任务",
        workspace=group["path"],
        group_id=group["id"],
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
    # 归档保护：还有一轮在跑就归档，用户会以为结果丢了（DSH 的归档前检查同一语义）
    if body.get("archived") and not body.get("force") and db.is_running(session_id):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "running",
                "message": "这一轮还在生成，归档会把它藏起来。要现在归档请确认。",
            },
        )
    row = db.update_session(
        session_id,
        title=body.get("title"),
        pinned=body.get("pinned"),
        archived=body.get("archived"),
    )
    if not row:
        raise HTTPException(status_code=404, detail="session not found")
    # 移动到别的分组：workspace 一起改，否则下一轮工具还在旧目录里读写
    if "groupId" in body:
        group = _pick_group(body.get("groupId"))
        row = db.move_session(session_id, group["id"], group["path"])
    return row


@app.delete("/api/sessions/{session_id}")
def delete_session(session_id: str):
    db.delete_session(session_id)
    checkpoints.delete_session(session_id)  # 文件快照跟着会话走，不留孤儿
    return {"ok": True}


@app.post("/api/sessions/{session_id}/rewind")
async def rewind_session(session_id: str, request: Request):
    """回滚到某条用户消息刚发出、还没回答的时刻（对照 ZCode rewind 语义）。

    同刀三件事：日志从该轮截断、内核状态重建、工作区文件还原成轮前快照。
    回滚后这条用户消息保留（用户可以编辑重发或直接重试）——这是主流的
    "回到发送前"语义，不是"删除这条消息"。
    """
    body = await request.json()
    message_id = (body.get("messageId") or "").strip()
    if not message_id:
        raise HTTPException(status_code=400, detail="缺少 messageId")
    if db.running_sessions().get(session_id):
        raise HTTPException(status_code=409, detail="这一轮还在生成中，先停止再回滚")

    anchor = events.find_turn_anchor(session_id, message_id)
    if not anchor:
        raise HTTPException(status_code=404, detail="没有找到这条消息对应的轮次")

    # 1) 文件还原（先还原再动日志：还原失败就直接报错，日志保持完整）
    session = db.get_session(session_id)
    workspace = (session or {}).get("workspace") or ""
    files = {"ok": True, "restored": 0, "removed": 0, "note": ""}
    if workspace and checkpoints.has(session_id, anchor["turnId"]):
        files = checkpoints.restore(session_id, Path(workspace), anchor["turnId"])
    elif workspace:
        files["note"] = "没有这一轮的文件快照（旧对话或首轮），只回滚了对话记录"

    # 2) 日志截断 + 3) 重建用户消息（保留原文与 id，用户可编辑重发）
    events.truncate_from(session_id, anchor["seq"])
    events.begin_turn(session_id, anchor["text"], message_id=anchor["messageId"])
    # begin_turn 会把会话标成"运行中"——回滚并不执行任何东西，立刻清掉，
    # 否则侧栏会一直转圈、新的消息也被 409 挡住
    db.clear_running(session_id)
    rebuild_thread_from_events(session_id)
    return {"ok": True, "turnId": anchor["turnId"], "files": files}


@app.post("/api/sessions/{session_id}/restore")
def restore_session(session_id: str):
    row = db.restore_session(session_id)
    if not row:
        raise HTTPException(status_code=404, detail="session not found")
    return row


@app.get("/api/sessions/{session_id}/messages")
def session_messages(session_id: str):
    """历史消息 = 事件日志的投影。lastSeq 给前端做增量续传的锚点。"""
    return {
        "messages": events.derive_messages(session_id),
        "lastSeq": events.last_seq(session_id),
        "running": db.is_running(session_id),
    }


@app.get("/api/sessions/{session_id}/events")
def session_events(session_id: str, since: int = 0, limit: int = 2000):
    """事件增量：断线/刷新后按 since=lastSeq 补齐，不用重拉整段历史。

    这是 ZCode（命令 inbox 的 seq）和 DSH（SessionEvent 的 seq）共有的能力。
    有了它，前端不需要"猜这一轮跑到哪了"——日志到哪就是哪。
    """
    items = events.list_events(session_id, since=since, limit=limit)
    return {
        "sessionId": session_id,
        "events": items,
        "lastSeq": events.last_seq(session_id),
        "hasMore": len(items) >= limit,
    }


@app.get("/api/sessions/{session_id}/deliverables")
def session_deliverables(session_id: str):
    """产物双源：工具声明（present）+ 轮次目录 diff。"""
    session = db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")
    return {
        "items": events.deliverables(session_id),
        "turns": events.turns(session_id),
    }


@app.get("/api/sessions/{session_id}/context")
def session_context(session_id: str):
    """上下文占用：给页脚显示"还剩多少额度"，以及解释什么时候会触发压缩。

    读数是**压缩后模型实际看到的量**（compact.effective）：压过之后还按全量
    显示，用户会看到一个永远降不下来的数字，以为压缩没生效。原来的全量另给
    rawTokens，界面对比着看才知道省了多少。
    """
    session = db.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")
    group = db.group_for_session(session_id)
    values = settings_store.values()
    eff = compact.effective(session_id)
    mem = memory.compose(session_id, (group or {}).get("id"), values)
    bd = ctx_util.breakdown(
        session_id, (group or {}).get("id"), values, mem["tokens"]
    )
    # 两个口径必须分开说清楚，否则界面会自相矛盾：
    #   tokens       = 会话消息（压缩能动的部分，框架中间件数的就是它）
    #   totalTokens  = 模型每轮实际吃到的输入 = 会话 + 系统提示 + 约定 + 记忆
    # 明细各项相加必然等于 totalTokens，用户对得上账才不会怀疑"数字是假的"。
    total = ctx_util.breakdown_total(bd)
    return {
        "tokens": eff["tokens"],
        "totalTokens": total,
        "rawTokens": eff["rawTokens"],
        "budget": values["ctx.budget"],
        "ratio": ctx_util.ratio(eff["tokens"]),
        "triggerTokens": ctx_util.trigger_tokens(),
        "pruneTokens": max(1000, int(values["ctx.budget"] * values["ctx.pruneAt"])),
        "prune": values["ctx.prune"],
        "compactAt": values["ctx.compactAt"],
        "strategy": values["ctx.strategy"],
        "keepMessages": values["ctx.keepMessages"],
        "memTokens": mem["tokens"],
        "messages": eff["count"],
        "rawMessages": eff["rawCount"],
        "compacted": eff["compacted"],
        "compaction": compact.describe(session_id),
        "breakdown": bd,
        "turns": events.turns(session_id),
        "spills": ctx_util.spill_files(Path(group["path"])) if group else [],
    }


# 同一会话的压缩串行化：连点两次不该发两次模型调用
_COMPACTING: set[str] = set()
_COMPACT_LOCK = threading.Lock()


@app.post("/api/sessions/{session_id}/compact")
def compact_session(session_id: str, keep: int = 0):
    """手动压缩：立刻把较早的对话压成一条摘要（主流 /compact 的 GUI 等价物）。

    失败文案照 dsh 的做法给稳定、可展示的原因，而不是抛一个 traceback：
    正在跑、没历史可压、模型没给出有用摘要，是三种完全不同的处理方式。
    """
    if not db.get_session(session_id):
        raise HTTPException(status_code=404, detail="session not found")
    if db.running_sessions().get(session_id):
        raise HTTPException(status_code=409, detail="这一轮还在跑，结束后再压缩")
    with _COMPACT_LOCK:
        if session_id in _COMPACTING:
            raise HTTPException(status_code=409, detail="已经在压缩中，请稍候")
        _COMPACTING.add(session_id)
    group = db.group_for_session(session_id)
    token = paths.set_cwd(group["path"]) if group else None
    try:
        out = compact.summarize_now(session_id, keep or None)
    except Exception as exc:  # noqa: BLE001 - 摘要失败要原样告诉用户
        raise HTTPException(status_code=502, detail=f"摘要失败：{exc}") from exc
    finally:
        if token is not None:
            paths.reset_cwd(token)
        with _COMPACT_LOCK:
            _COMPACTING.discard(session_id)
    if not out.get("ok"):
        raise HTTPException(status_code=400, detail=out.get("detail") or "无法压缩")
    return {"ok": True, **out, "context": session_context(session_id)}


# ---------------- 权限与审批 ----------------

def _require_session(session_id: str) -> dict[str, Any]:
    row = db.get_session(session_id)
    if not row:
        raise HTTPException(status_code=404, detail="session not found")
    return row


@app.get("/api/permissions")
def get_permissions(sessionId: str = ""):
    """当前会话的权限状态：给输入框下方的选择器用。

    sessionId 为空时返回"全局默认"——草稿页（还没建会话）也要能显示并预选
    权限，否则那颗药丸在新建任务页上是个点不动的死按钮。
    """
    if not sessionId:
        policy = permissions.policy_of("")
        return {
            "sessionId": "",
            **policy,
            "preset": permissions.preset_name(""),
            "presets": permissions.PRESETS,
            "pending": [],
        }
    _require_session(sessionId)
    policy = permissions.policy_of(sessionId)
    return {
        "sessionId": sessionId,
        **policy,
        "preset": permissions.preset_name(sessionId),
        "presets": permissions.PRESETS,
        "pending": permissions.pending(sessionId),
    }


@app.put("/api/permissions")
async def put_permissions(request: Request):
    body = await request.json()
    session_id = (body.get("sessionId") or "").strip()
    _require_session(session_id)
    try:
        permissions.set_policy(
            session_id,
            mode=body.get("mode"),
            approval=body.get("approval"),
            allow_tools=body.get("allowTools"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    policy = permissions.policy_of(session_id)
    # 审计：权限变更进事件日志，事后能回答"这轮为什么能写盘"
    events.append(session_id, "control", "permission/mode", {
        "mode": policy["mode"], "approval": policy["approval"], "at": int(time.time() * 1000),
    })
    return {"sessionId": session_id, **policy, "preset": permissions.preset_name(session_id)}


@app.get("/api/approvals")
def list_approvals(sessionId: str | None = None):
    """待授权队列。前端轮询它，断线重连后也能看到还没处理的请求。"""
    return {"pending": permissions.pending(sessionId), "audit": permissions.audit(sessionId) if sessionId else []}


@app.post("/api/approvals/{approval_id}")
async def decide_approval(approval_id: str, request: Request):
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:
        pass
    decision = body.get("decision") or "deny"
    try:
        return permissions.resolve(approval_id, decision, via=body.get("via") or "user")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------- 搜索 ----------------

@app.get("/api/search")
def search_all(
    q: str,
    scopes: str = "sessions,messages,files,groups",
    groupId: str | None = None,
    limit: int = 12,
):
    """全局搜索：任务 / 消息 / 文件 / 分组，来源一并返回。

    没有前端过滤可用：消息正文在事件日志里、文件在磁盘上。
    """
    wanted = [s.strip() for s in scopes.split(",") if s.strip()]
    return search.search(q, scopes=wanted, group_id=groupId, limit=max(1, min(limit, 50)))


@app.get("/api/web/search")
def web_search_api(q: str, maxResults: int = 0):
    """网页搜索：给搜索面板的「网页」页用，返回带来源的结果。"""
    try:
        return web.search(q, maxResults or None)
    except web.WebError as exc:
        raise HTTPException(status_code=502, detail={"code": exc.code, "message": str(exc)}) from exc


# ---------------- 设置与参数 ----------------

# XWiki 密码打码哨兵：GET 回掩码而不是明文（前端拿到掩码原样回传 = 不改动）。
# 与 providers 的 key_masked 同一思路；本机单用户应用，重点是别在网络上反复传明文。
XWIKI_PW_MASK = "••••••••"


@app.get("/api/settings")
def get_settings():
    """返回原始 KV（主题/字号等前端偏好）加上可视化参数当前值。"""
    raw = db.load_settings()
    if raw.get("xwiki.password"):
        raw = {**raw, "xwiki.password": XWIKI_PW_MASK}
    return {"settings": raw, "values": settings_store.values()}


@app.get("/api/settings/schema")
def settings_schema():
    """参数清单：前端按 schema 渲染，不再硬编码每一行。"""
    return settings_store.describe()


# ---------------- 资料库（文件夹树，搬自老项目 folder_tree.py） ----------------

@app.get("/api/library")
def library_tree():
    """整棵资料库树：文件夹（path/depth/intro）+ 每层条目数 + 缩进文本。"""
    return library.tree()


@app.get("/api/library/search")
def library_search(q: str, limit: int = 10):
    """混合检索（切块向量 + 关键词 + LIKE 保底），前端搜索框与工具共用一套。"""
    return library.search(q, limit)


@app.get("/api/library/entry")
def library_entry_get(id: str):
    return library.read_entry(id)


@app.put("/api/library/entry")
async def library_entry_put(request: Request):
    """新建 / 更新条目。带 id 就是更新，不带就是新建。"""
    body = await request.json()
    if body.get("id"):
        return library.update_entry(
            str(body["id"]),
            title=body.get("title"),
            content=body.get("content"),
            folder_id=body.get("folderId"),
        )
    return library.create_entry(
        str(body.get("title") or ""), str(body.get("content") or ""),
        str(body.get("folderId") or ""),
    )


@app.delete("/api/library/entry")
def library_entry_delete(id: str):
    return library.delete_entry(id)


@app.post("/api/library/folder")
async def library_folder_post(request: Request):
    """新建分组（老项目 UI：每个夹自带「🗂️ 加子夹」按钮）。"""
    body = await request.json()
    return library.create_folder(
        str(body.get("name") or ""), str(body.get("parentId") or ""),
        str(body.get("intro") or ""),
    )


@app.patch("/api/library/folder")
async def library_folder_patch(request: Request):
    """改分组（name/intro）或移动（parentId）。一次只做一件事，字段齐了算移动。"""
    body = await request.json()
    gid = str(body.get("id") or "")
    if "parentId" in body:
        return library.move_group(gid, str(body.get("parentId") or ""))
    return library.update_folder(gid, body.get("name"), body.get("intro"))


@app.delete("/api/library/folder")
def library_folder_delete(id: str, mode: str = "move_up"):
    """删分组：mode=move_up（默认，子夹与条目上移）| cascade（子夹删、条目去根级）。
    分组只是分类，任何模式都不删条目内容（老项目同约定）。"""
    return library.delete_group(id, mode)


@app.post("/api/library/upload")
async def library_upload(request: Request, folderId: str = ""):
    """上传文件 → 解析成文本 → 建条目（老项目「📤 上传到此夹」的同职能端点）。

    解析复用图谱库的 parse_file（pdf/docx/图片/文本类同一条管线），入库后走
    同一套递归重叠切块 + 向量化检索。"""
    import tempfile
    from pathlib import Path

    from app.docgraph_ingest import parse_file

    form = await request.form()
    f = form.get("file")
    if f is None or isinstance(f, str):
        raise HTTPException(status_code=400, detail="缺少 file 字段")
    suffix = Path(str(f.filename or "")).suffix.lower()
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(await f.read())
        tmp_path = tmp.name
    try:
        text, _notes = parse_file(tmp_path)
    finally:
        Path(tmp_path).unlink(missing_ok=True)
    title = Path(str(f.filename or "未命名")).stem or "未命名"
    return library.create_entry(title, text, folderId)


# ---------------- 图谱库（文档图谱：文档=节点、受控词表、自动织边） ----------------

@app.get("/api/docgraph")
def docgraph_view():
    """整图投影（前端力导向画布）：文档/词表节点/边 + 待审计数。"""
    view = docgraph.graph_view()
    view["pendingCount"] = docgraph.list_pending()["count"]
    return view


@app.get("/api/docgraph/doc")
def docgraph_doc(id: str, withText: bool = False):
    return docgraph.get_doc(id, with_text=withText)


@app.post("/api/docgraph/save")
async def docgraph_save(request: Request):
    """纯文本入库（界面粘贴 / 智能体转存）。后台解析织边，立刻返回文档 id。"""
    body = await request.json()
    r = docgraph.begin_doc(
        str(body.get("title") or ""), str(body.get("text") or ""),
        str(body.get("path") or ""))
    if r.get("error"):
        raise HTTPException(400, r["error"])
    if not r.get("dup"):
        docgraph_ingest_spawn(r["id"])
    return r


@app.post("/api/docgraph/upload")
async def docgraph_upload(file: UploadFile = File(...)):
    """原文件上传：落盘保存原件（图谱库只做索引，永不改动原件），后台解析。"""
    from app.config import settings as cfg

    name = Path(file.filename or "未命名").name or "未命名"
    folder = Path(cfg.data_dir) / "docgraph_files"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{uuid.uuid4().hex[:8]}_{name}"
    dest.write_bytes(await file.read())
    r = docgraph.begin_doc(name, "", str(dest))
    if r.get("error"):
        raise HTTPException(400, r["error"])
    if not r.get("dup"):
        docgraph_ingest_spawn(r["id"])
    return {**r, "stored": str(dest)}


@app.get("/api/docgraph/search")
def docgraph_search(q: str, limit: int = 8):
    return docgraph.search(q, limit)


@app.get("/api/docgraph/pending")
def docgraph_pending():
    return docgraph.list_pending()


@app.post("/api/docgraph/pending")
async def docgraph_pending_act(request: Request):
    """待审处置：{id, action: confirm|reject}。"""
    body = await request.json()
    fn = docgraph.confirm_pending if body.get("action") == "confirm" else docgraph.reject_pending
    r = fn(str(body.get("id") or ""))
    if r.get("error"):
        raise HTTPException(400, r["error"])
    return r


@app.get("/api/docgraph/lint")
def docgraph_lint():
    return docgraph.lint()


@app.post("/api/docgraph/retry")
async def docgraph_retry(request: Request):
    """失败文档重试：清掉 failed 态重新起线程。"""
    body = await request.json()
    doc_id = str(body.get("id") or "")
    doc = docgraph.get_doc(doc_id)
    if not doc.get("id"):  # get_doc 的 error 列被复用作备注，只以有无 id 判存在
        raise HTTPException(404, str(doc.get("error") or "文档不存在"))
    with db.connect() as conn:
        conn.execute(
            "UPDATE docgraph_docs SET status='processing', error='' WHERE id=?", (doc_id,))
    docgraph_ingest_spawn(doc_id)
    return {"status": "ok", "id": doc_id}


@app.post("/api/docgraph/delete")
async def docgraph_delete(request: Request):
    body = await request.json()
    r = docgraph.delete_doc(str(body.get("id") or ""))
    if r.get("error"):
        raise HTTPException(404, r["error"])
    return r


def docgraph_ingest_spawn(doc_id: str) -> None:
    """延迟导入起后台线程（避免 api 层直接依赖 ingest 内部）。"""
    from app import docgraph_ingest

    docgraph_ingest.spawn(doc_id)


# ---------------- 远程访问隧道（frp，搬自老项目 tunnel.py） ----------------

@app.get("/api/tunnel")
def tunnel_status():
    """隧道状态 + 配置（token 打码）+ frpc 是否就位。"""
    return tunnel.status()


@app.put("/api/tunnel")
async def tunnel_update(request: Request):
    body = await request.json()
    tunnel.save_config(body or {})
    return tunnel.status()


@app.post("/api/tunnel/start")
def tunnel_start():
    tunnel.start()
    return tunnel.status()


@app.post("/api/tunnel/stop")
def tunnel_stop():
    tunnel.stop()
    return tunnel.status()


@app.put("/api/settings")
async def put_settings(request: Request):
    body = await request.json()
    values = body.get("settings") if isinstance(body.get("settings"), dict) else body
    values = values or {}
    # 掩码哨兵原样回传 = 用户没改密码，不落库（落了就把真密码盖掉了）
    values = {k: v for k, v in values.items() if v != XWIKI_PW_MASK}
    # 主题/字号这类前端偏好照旧存 KV；内核参数走白名单 + 类型校验
    extra = {k: v for k, v in values.items() if k not in settings_store.DEFAULTS}
    if extra:
        db.save_settings(extra)
    before = settings_store.values().get("mcp.servers")
    out = settings_store.update(values)
    # MCP 配置变了就在后台重连：不阻塞这次保存，也让旧的会话/工具表尽快换掉
    if out.get("mcp.servers") != before:
        asyncio.get_running_loop().run_in_executor(None, _mcp_boot)
    return {"settings": db.load_settings(), "values": out}


# ---------------- 供应商（用户特化：多供应商可编辑） ----------------

def _sync_active_model(model: str) -> None:
    """供应商侧确定模型后，把 kernel 用的 model.name 同步过去。

    两处状态必须一致：providers.active 决定 base_url/密钥，settings 的
    model.name 决定请求里写哪个型号。只改一处会出现"界面显示 A、实际跑 B"。
    """
    if model:
        settings_store.update({"model.name": model})


@app.get("/api/providers")
def get_providers():
    """供应商清单（密钥脱敏）+ 当前生效的供应商与模型。"""
    return providers.describe()


@app.put("/api/providers")
async def put_providers(request: Request):
    body = await request.json()
    try:
        out = providers.save(body if isinstance(body, dict) else {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _sync_active_model(out["active"]["model"])
    return out


@app.post("/api/providers/active")
async def put_active_provider(request: Request):
    """切换当前供应商/模型（模型选择器的药丸走这里）。"""
    body = await request.json()
    try:
        out = providers.set_active(str(body.get("provider") or ""), str(body.get("model") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _sync_active_model(out["active"]["model"])
    return out


@app.post("/api/providers/test")
async def test_provider(request: Request):
    """测试连接：用给的地址与密钥拉一次 /models。

    为什么要在服务端测而不是前端直连：浏览器直连会被 CORS 挡掉，而那些
    OpenAI 兼容网关大多不发 CORS 头——直连测出来的"失败"是假失败。
    这里只允许 http/https（明确拒绝 file:// 之类），环回地址放行（Ollama）。
    它和 web_fetch 的 SSRF 防护不是一回事：这是用户自己配置的出站连接。
    """
    body = await request.json()
    base = str(body.get("base_url") or "").strip().rstrip("/")
    key = str(body.get("api_key") or "").strip()
    pid = str(body.get("provider") or "")
    # 前端没传地址/密钥时回落到库里已存的那份：页面上看到的就是生效值，
    # 用户只点"测试"不该因为少传一个字段就报错
    stored = (providers.by_id(pid) if pid else None) or providers.active()
    if not base:
        base = str(stored.get("base_url") or "").strip().rstrip("/")
    # 前端不会回传明文密钥（只回掩码）：没给就用库里已存的那份
    if not key or "•" in key:
        key = ((stored or {}).get("api_key") or "").strip()
    if not base:
        return {"ok": False, "detail": "先填 API 域名（base URL）"}
    if not base.lower().startswith(("http://", "https://")):
        return {"ok": False, "detail": "地址必须以 http:// 或 https:// 开头"}
    url = base + "/models"
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        return {"ok": False, "detail": f"连不上：{type(exc).__name__} {exc}"[:300]}
    if resp.status_code == 401:
        return {"ok": False, "status": 401, "detail": "密钥无效（401）"}
    if resp.status_code == 404:
        return {"ok": False, "status": 404, "detail": "地址不对（404）：确认 base URL 是否要带 /v1"}
    if resp.status_code >= 400:
        return {"ok": False, "status": resp.status_code, "detail": f"HTTP {resp.status_code}：{resp.text[:200]}"}
    ids: list[str] = []
    try:
        data = resp.json()
        for item in (data.get("data") or [])[:200]:
            if isinstance(item, dict) and item.get("id"):
                ids.append(str(item["id"]))
    except ValueError:
        return {"ok": False, "status": resp.status_code, "detail": "返回的不是 JSON：地址可能指向了网页而不是 API"}
    return {"ok": True, "status": resp.status_code, "models": ids, "detail": f"连上了，{len(ids)} 个模型"}


# ---------------- 工作流（用户特化） ----------------
#
# dsh / ZCode 都没有"用户可编排的 workflow"，这是用户明确要求的特化。
# 定义在 data/workflows/*.json，每步一个子代理串行执行，{{input}} / {{prev}} 可引用。

@app.get("/api/workflows")
def workflows_list():
    return {"workflows": workflows.list_workflows(), "dir": str(workflows.dir_())}


@app.put("/api/workflows")
async def workflows_save(request: Request):
    body = await request.json()
    try:
        item = workflows.save(body)
    except workflows.WorkflowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"workflow": item, "workflows": workflows.list_workflows()}


@app.delete("/api/workflows/{name}")
def workflows_delete(name: str):
    try:
        ok = workflows.delete(name)
    except workflows.WorkflowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": ok, "workflows": workflows.list_workflows()}


@app.post("/api/workflows/{name}/run")
def workflows_run(name: str, request: Request, body: dict[str, Any] | None = None):
    """同步跑一遍：每步一次模型调用，返回每步产出。

    用同步 def（不是 async）：FastAPI 会把它丢到线程池，不阻塞事件循环，
    也不会让 SSE 流卡住——工作流跑的时候主对话照样能继续聊。
    """
    payload = body or {}
    try:
        return workflows.run(name, str(payload.get("input") or ""))
    except workflows.WorkflowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------- Hooks（生命周期钩子） ----------------

@app.get("/api/hooks")
def hooks_status():
    """两层配置的发现结果、项目 hook 信任状态。"""
    return hooks.overview()


@app.post("/api/hooks/trust")
async def hooks_trust(request: Request):
    """审阅后用 digest 批准某个项目 hook；声明一变 digest 就变，需要重新批准。"""
    body = await request.json()
    digest = str(body.get("digest") or "")
    result = hooks.grant(digest)
    if not result:
        raise HTTPException(status_code=404, detail="没有找到这个待信任的 hook 声明")
    return result


@app.post("/api/hooks/revoke")
async def hooks_revoke(request: Request):
    body = await request.json()
    if not hooks.revoke(str(body.get("digest") or "")):
        raise HTTPException(status_code=404, detail="这条授权不存在")
    return {"ok": True}


@app.get("/api/hooks/audit")
def hooks_audit(sessionId: str | None = None, limit: int = 100):
    """hook 执行审计（log-only 事件；不进消息派生）。"""
    return {"items": hooks.audit(sessionId or "", limit)}


# ---------------- MCP ----------------

@app.get("/api/mcp")
def mcp_status():
    """服务器状态 + 配置解析错误。前端插件页据此显示"连上了几个、有几个工具"。"""
    configs, error = mcp.parse_config(str(settings_store.values().get("mcp.servers") or ""))
    data = mcp.manager.status()
    data["configError"] = error
    data["configured"] = len(configs)
    return data


@app.post("/api/mcp/reload")
async def mcp_reload():
    """手动重连。配置没变也强制重来一次——用户改了服务器那边的环境时会用到。"""
    configs, error = mcp.parse_config(str(settings_store.values().get("mcp.servers") or ""))
    if error:
        raise HTTPException(status_code=400, detail=error)
    await asyncio.to_thread(mcp.manager.reload, configs)
    return mcp.manager.status()


# ---------------- 记忆（三层） ----------------

def _memory_refs(session_id: str | None, group_id: str | None) -> tuple[dict, dict | None]:
    """解析这次要展示哪一层：会话决定了分组，显式 groupId 优先。

    未分组的会话在对话时落在默认分组（工具 cwd 也是那里），所以这里同样回退，
    否则界面显示"组内记忆为空"、磁盘上却真有一份，用户会以为写丢了。
    """
    session = db.get_session(session_id) if session_id else None
    gid = group_id or (session or {}).get("groupId")
    if not gid and session:
        gid = db.ensure_default_group()["id"]
    group = db.get_group(gid) if gid else None
    return session or {}, group


@app.get("/api/memory")
def read_memory(sessionId: str | None = None, groupId: str | None = None):
    """三层记忆 + 实际注入预览。前端保存后重拉这一个接口就能刷新全部卡片。"""
    session, group = _memory_refs(sessionId, groupId)
    sid = session.get("id") or ""
    values = settings_store.values()
    effective = memory.compose(sid, (group or {}).get("id"), values)
    return {
        "session": {"id": sid, "title": session.get("title")} if sid else None,
        "group": group,
        "layers": effective["layers"],
        "effective": {
            "text": effective["text"],
            "tokens": effective["tokens"],
            "chars": effective["chars"],
        },
        "auto": memory.session_digest(sid) if sid else [],
        "values": {k: values[k] for k in values if k.startswith("mem.")},
    }


@app.put("/api/memory")
async def write_memory(request: Request):
    body = await request.json()
    scope = (body.get("scope") or "").strip()
    ref = (body.get("ref") or "").strip()
    text = body.get("text") or ""
    if scope not in ("global", "group", "session"):
        raise HTTPException(status_code=400, detail="scope 只能是 global / group / session")
    if scope == "group" and not db.get_group(ref):
        raise HTTPException(status_code=404, detail="group not found")
    if scope == "session" and (not ref or not db.get_session(ref)):
        # 会话可能还没落库（新任务第一次提问前），此时拒绝写入，避免产生孤儿记忆
        raise HTTPException(status_code=404, detail="session not found")
    item = memory.write(scope, ref, text)
    return {"layer": item, "ok": True}


@app.delete("/api/memory")
def delete_memory(scope: str, ref: str = ""):
    if scope not in ("global", "group", "session"):
        raise HTTPException(status_code=400, detail="scope 只能是 global / group / session")
    return {"layer": memory.clear(scope, ref), "ok": True}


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
    asyncio.create_task(run_automation(get_agent, item, advance=False))
    return {"ok": True}


# ---------------- 聊天 ----------------

@app.post("/api/chat")
async def chat(request: Request):
    body = await request.json()
    messages = body.get("messages", [])
    session_id = body.get("id") or body.get("sessionId") or str(uuid.uuid4())
    # 本轮用户输入 = 客户端数组里最后一条 user 消息。以前取"第一条"是错的：
    # transport 发的是全量历史，第二条起 TURN_START 会重复第一问（实测
    # 会话 42690063 两轮同文）。编辑/重新生成的语义也要求取末尾——
    # 客户端（ai@7）已经把截断点之后的消息删掉，末尾正是本轮那条。
    user_text = _last_user_text(messages)
    # 本轮图片引用：前端已不开独立图片附件通道（用户特化 2026-12-01），
    # 图片入口是 ① 旧客户端仍可能发的 data-image part（兼容保留）＋
    # ② 文本里的 @路径 指向图片文件（_extract_image_mentions，主要入口）。
    image_parts: list[dict] = []
    if messages and isinstance(messages[-1], dict) and messages[-1].get("role") == "user":
        for p in messages[-1].get("parts") or []:
            if not isinstance(p, dict):
                continue
            # AI SDK v7 自定义 data part（同 data-subagent）：data 里是中立图片引用
            if p.get("type") == "data-image" and isinstance(p.get("data"), dict):
                image_parts.append(p["data"])

    session = db.get_session(session_id)
    if session:
        group = db.get_group(session.get("groupId") or "") or db.ensure_default_group()
    else:
        group = _pick_group(body.get("groupId"))
        # 用调用方给的 id 建行：否则事件写在 session_id 下、列表里另有一行空任务，
        # 表现为"这条对话在侧栏里点开是空的"（客户端自带 id 时必现）。
        session = db.create_session(
            title=user_text[:40] or "新任务",
            workspace=group["path"],
            group_id=group["id"],
            session_id=session_id,
        )

    # @路径 → 图片引用（用户特化的主要图片入口）。workspace 就位后才能解析。
    for p in _extract_image_mentions(user_text, group["path"]):
        if not any((x.get("image") or "") == p["image"] for x in image_parts):
            image_parts.append(p)

    # ---- 编辑 / 重新生成（AI SDK 主流协议：trigger + messageId）----
    # 客户端（ai@7 sendMessage/regenerate 语义）已经把 messageId 之后的
    # 消息从界面上删掉了；服务端对齐同一刀：截断事件日志 + 重建内核状态。
    # 两者起点相同（该消息所在轮的 TURN_START），差异只在文本来源：
    # 编辑用客户端发来的新文本，重新生成用日志原文（客户端没改过文案）。
    # 首问命名只在第一轮生效：截断后日志可能为空（编辑第一问），此时重建
    # 标题也是合理的主流行为。
    truncated = False
    trigger = body.get("trigger") or "submit-message"
    message_id = body.get("messageId")
    anchor = events.find_turn_anchor(session_id, message_id) if message_id else None
    if anchor:
        removed = events.truncate_from(session_id, anchor["seq"])
        truncated = removed > 0
        if trigger == "regenerate-message" and anchor["text"]:
            user_text = anchor["text"]

    # 参数可能刚被改过：这里取一次，指纹变了就重建（不阻塞这一轮的流式输出）
    agent = get_agent()
    if truncated:
        # 顺序不能颠倒：必须先重建内核（此时日志里还没有本轮），再 begin_turn
        # 写 TURN_START——否则重建投影会把本轮用户消息算进去，流式阶段再加一次
        # 就是重复消息。
        rebuild_thread_from_events(session_id)
    # 生命周期 hook（主流 dsh/ZCode 同款五事件）：SessionStart 只在会话首轮，
    # UserPromptSubmit 每轮提交前。二者的 additionalContext 合成一条，塞进本轮
    # 系统提示；UserPromptSubmit 可以 block 这一轮（阻止提交）。
    is_first_turn = not events.has_events(session_id)
    hook_text = ""
    if is_first_turn:
        start = hooks.run("SessionStart", session_id, {"source": "startup"},
                          workspace=group["path"], audited=False)
        hook_text = start.additional_context
    submitted = hooks.run("UserPromptSubmit", session_id, {"prompt": user_text},
                          workspace=group["path"], audited=False)
    if submitted.additional_context:
        hook_text = (hook_text + "\n" + submitted.additional_context).strip()
    if submitted.decision == "deny":
        # 主流：UserPromptSubmit 阻断后模型不启动，消息也不写日志（等于没发出来）
        err = json.dumps({
            "type": "error",
            "errorText": f"输入被 hook 拒绝：{submitted.reason or 'UserPromptSubmit hook blocked'}",
        }, ensure_ascii=False)
        return StreamingResponse(
            iter([f"data: {err}\n\n"]),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "x-vercel-ai-ui-message-stream": "v1"},
        )

    # 先落 turn/start：浏览器中途关掉，用户消息也不会丢。
    # 沿用客户端的消息 id（主流设计：id 由客户端生成、服务端持久化），
    # 编辑/重新生成的锚点才找得到；客户端没带 id（桌面旧端）就服务端自发生成。
    # 是否编辑了第一问：必须在 begin_turn 之前判定（新轮一写入 has_events 就为真）
    first_turn_edited = truncated and is_first_turn
    turn = events.begin_turn(
        session_id,
        user_text,
        message_id=_last_user_message_id(messages) or (anchor["messageId"] if anchor else None),
        auto_title=not events.has_events(session_id),
    )
    if first_turn_edited:
        # 编辑的是第一问且日志已空：标题跟着新首问走（用户手动改过就不动）
        db.retitle_if_auto(session_id, user_text)
    # 图片 part 落成独立事件：事件日志是唯一真相，刷新/回滚后还能派生出图片。
    # 只记工作区引用（.c4e/images/<sha>），不把 base64 塞进 SQLite。
    for p in image_parts:
        events.append(session_id, turn["turnId"], events.PART_IMAGE, {
            "path": p.get("image") or "",
            "mediaType": p.get("mediaType") or "image/png",
            "name": p.get("name") or "图片",
            "width": int(p.get("width") or 0), "height": int(p.get("height") or 0),
        })
    USAGE["requests"] += 1

    async def agen():
        box: dict[str, Any] = {"presented": [], "changed": [], "status": "ok"}
        recorder = TurnRecorder(session_id, turn["turnId"])
        # 空轮检测：上游瞬时故障时模型一个字都不吐，turn 照样 ok 结束——
        # 用户看到的是"没反应"。有实质内容（文本增量/工具调用/子代理帧）才算数。
        saw_content = False
        try:
            async for sse_frame in _async_frames(agent, messages, session_id, group, box,
                                                  hook_text, image_parts=image_parts):
                if '"tool-input-available"' in sse_frame:
                    USAGE["tool_calls"] += 1
                if any(
                    marker in sse_frame
                    for marker in ('"text-delta"', '"tool-input-available"', '"data-subagent"')
                ):
                    saw_content = True
                recorder.feed(sse_frame)
                yield sse_frame
            if not saw_content and box["status"] == "ok":
                box["status"] = "empty"
                events.append(session_id, turn["turnId"], events.NOTICE, {
                    "kind": "empty-turn",
                    "text": "本轮没有生成任何内容（上游模型瞬时故障）。请直接重试。",
                })
                err = json.dumps(
                    {"type": "error", "errorText": "本轮没有生成任何内容（上游模型瞬时故障），请重试"},
                    ensure_ascii=False,
                )
                yield f"data: {err}\n\n"
        except Exception:
            box["status"] = "error"
            raise
        finally:
            recorder.commit(
                status=box["status"],
                presented=box["presented"],
                changed=box["changed"],
            )
            # 这一轮结束了：撤掉还没人回答的授权请求，别让工具线程挂到超时
            permissions.cancel_session(session_id, reason="cancelled")
            # Stop hook：一轮结束。主流里 block 表示"不要结束、带反馈再来一轮"，
            # 我们只记审计 + NOTICE，不自动续轮（避免 SSE 内嵌套再跑模型）。
            try:
                stopped = hooks.run(
                    "Stop", session_id,
                    {"last_assistant_message": "", "stop_hook_active": False},
                    workspace=group["path"], turn_id=turn["turnId"],
                )
                if stopped.decision == "deny" and stopped.reason:
                    events.append(session_id, turn["turnId"], events.NOTICE, {
                        "kind": "hook-stop-feedback", "text": stopped.reason[:2000],
                    })
            except Exception:
                pass
            # 组内记忆的自动进度：在提交之后写，失败的轮次也要留痕
            try:
                memory.digest_turn(
                    group, user_text, box["changed"], box["status"]
                )
            except Exception:
                # 记忆写失败不能影响这一轮的收尾
                pass

    return StreamingResponse(
        agen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "x-vercel-ai-ui-message-stream": "v1",
        },
    )


async def _async_frames(
    agent, messages: list[dict], session_id: str, group: dict[str, Any], box: dict[str, Any],
    hook_text: str = "",
    image_parts: list[dict] | None = None,
):
    """把同步的 LangGraph 流包成异步生成器，避免在事件循环里阻塞。

    生产环境应改用 agent.astream()（真异步）；这里用线程池桥接，
    保证 demo 在单进程 uvicorn 下也能流式输出而不卡住其他请求。

    box 是这一轮的"副产品"出口：
    - presented：工具通过 present.declare() 声明的产出物（ContextVar 只在本线程可见）
    - changed：轮次前后目录指纹的差异（客观事实，不依赖模型自觉）
    """
    loop = asyncio.get_running_loop()
    q: asyncio.Queue[str | None] = asyncio.Queue()
    workspace = group["path"]

    def pump():
        # cwd 与记忆块都必须在这条线程里设置：模型与工具都在本线程内被调用，
        # ContextVar 才会生效；在主线程 set 对线程池无效。
        token = paths.set_cwd(workspace)
        stoken = permissions.set_session(session_id)
        htoken = hooks.set_turn_context(hook_text)
        tools_module.reset_reads()
        ptoken = present.begin()
        # 记忆一轮只拼一次：中间多步工具调用看到的是同一份背景
        block = memory.compose(session_id, group["id"])["text"]
        mtoken = memory.set_block(block)
        # 运行环境（时间/目录/git）同样一轮算一次：每步重算会让系统提示持续
        # 变化，前缀缓存全部失效。距上条消息的间隔用上一轮结束时间估算。
        elapsed = None
        try:
            prev = events.turns(session_id, limit=2)
            prev_at = next((t.get("at") for t in prev if t.get("at")), None)
            if prev_at:
                elapsed = int((time.time() * 1000 - int(prev_at)) / 60000)
        except Exception:  # noqa: BLE001 - 时间信息不该影响本轮
            elapsed = None
        etoken = env_context.set_block(env_context.build(workspace, elapsed))
        before = snapshot.take(workspace)
        # 轮前文件快照（对照 ZCode git checkpoint）：回滚 = 会话截断 + 文件还原，
        # 两者必须同刀。失败不抛——快照是保险，不该弄坏这轮对话。
        ck_turn = (db.running_sessions().get(session_id) or {}).get("turnId") or ""
        if ck_turn:
            checkpoints.capture(session_id, Path(workspace), ck_turn)
        # 子智能体的面板帧也走这条队列：task 工具在执行期间直接把
        # data-subagent 帧推进来，SSE 那头不需要感知"哪条帧来自哪个代理"
        semit = subagent.set_emitter(
            lambda frame: loop.call_soon_threadsafe(q.put_nowait, frame)
        )

        def emit_stream(image_as_text: dict[str, str] | None = None) -> bool:
            """跑一轮模型流并把帧推进队列。返回是否吐过实质内容帧。

            只传本轮新消息：历史由 checkpointer 按 thread_id 自动恢复，
            全量重传会导致消息重复——这是多轮 Agent 最常见的坑。
            图片引用（data-image part + @路径提取，用户特化）合并进本轮
            消息的 parts，由 to_langchain_messages 统一转 provider 块。
            """
            turn_messages = messages[-1:]
            if image_parts:
                last = dict(turn_messages[0]) if turn_messages else {"role": "user", "parts": []}
                last["parts"] = list(last.get("parts") or []) + [
                    {"type": "data-image", "data": p} for p in image_parts
                ]
                turn_messages = [last]
            raw = stream_events(agent, turn_messages, session_id,
                                workspace=workspace, image_as_text=image_as_text)
            saw = False
            for frame in translate(raw):
                if '"text-delta"' in frame or '"tool-input-available"' in frame:
                    saw = True
                loop.call_soon_threadsafe(q.put_nowait, frame)
            return saw

        def emit_error(text: str) -> None:
            err = json.dumps({"type": "error", "errorText": text}, ensure_ascii=False)
            loop.call_soon_threadsafe(q.put_nowait, f"data: {err}\n\n")

        try:
            reset_finish_reason()
            emit_stream()
        except Exception as exc:
            # 用户特化（2026-11-30）：默认多模态，provider 明确拒绝图片时才 OCR
            # 降级重试。主流 dsh/ZCode 都禁止失败后重试（请求前就按能力投影），
            # 这里按用户指示偏离主流，注释留痕便于面试讲清楚。
            # 图片来源 = data-image part（旧客户端兼容）+ @路径提取（新主入口）。
            image_data = [p for p in (image_parts or []) if isinstance(p, dict)]
            if image_data and ocr.is_image_unsupported(exc):
                fallback: dict[str, str] = {}
                for pd in image_data:
                    ref = str(pd.get("image") or "")
                    data = media.resolve_image(workspace, {"path": ref})
                    text, ok = ocr.image_to_text(data) if data else ("", False)
                    fallback[ref] = ocr.build_fallback_text(
                        pd.get("name") or "图片", text, ok
                    )
                    events.append(session_id, ck_turn or "turn", events.NOTICE, {
                        "kind": "ocr-fallback",
                        "text": f"模型不支持图片，已 OCR 转换：{pd.get('name') or '图片'}",
                    })
                try:
                    emit_stream(fallback)  # OCR 后重试这一轮
                except Exception as exc2:
                    emit_error(str(exc2))
            elif (settings_store.values().get("ctx.overflowRetry", True)
                  and provider_errors.is_context_overflow(exc)):
                # 撞模型窗口的救场（对照 ZCode reactive-compact / dsh
                # compactIfNeeded 的 context-overflow 触发）：先压一次再重试，
                # 而不是把这个字面报错丢给用户——他不知道该删什么。
                # 只重试一次：压完还溢出说明单条消息本身就超窗口，再试没意义。
                try:
                    res = compact.summarize_now(session_id)
                except Exception as exc2:  # noqa: BLE001 - 压缩失败也要给原始原因
                    res = {"ok": False, "detail": str(exc2)}
                events.append(session_id, ck_turn or "turn", events.NOTICE, {
                    "kind": "overflow-compact",
                    "text": (
                        f"上下文超出模型窗口，已自动压缩（{res.get('items', 0)} 条 → "
                        f"{res.get('after', 0)} tokens）后重试"
                        if res.get("ok")
                        else f"上下文超出模型窗口，自动压缩未成功：{res.get('detail')}"
                    ),
                })
                if res.get("ok"):
                    try:
                        emit_stream()
                    except Exception as exc3:
                        emit_error(str(exc3))
                else:
                    emit_error(
                        "上下文超出模型窗口，自动压缩没能解决"
                        f"（{res.get('detail') or '原因未知'}）。"
                        "可以新建一个任务，或在「上下文与压缩」里把预算调小、开启分层裁剪。"
                    )
            else:
                emit_error(str(exc))
        finally:
            # 最后一次模型调用仍是"被输出上限截断"：明确告诉用户没写完、是上限卡住的，
            # 而不是让他自己猜为什么话到一半停了。
            if provider_errors.is_truncation_reason(last_finish_reason()):
                events.append(session_id, ck_turn or "turn", events.NOTICE, {
                    "kind": "output-truncated",
                    "text": "输出达到单次上限，自动续写次数也用尽了。可以在「模型设置」里"
                            "提高单次输出上限（max_tokens），或让我分几次写。",
                })
            subagent.reset_emitter(semit)
            box["presented"] = present.drain()
            box["changed"] = [
                i for i in snapshot.diff(before, snapshot.take(workspace))
                if i["change"] != "delete"
            ]
            present.reset(ptoken)
            paths.reset_cwd(token)
            permissions.reset_session(stoken)
            hooks.reset_turn_context(htoken)
            memory.reset_block(mtoken)
            env_context.reset_block(etoken)
            loop.call_soon_threadsafe(q.put_nowait, None)

    asyncio.create_task(asyncio.to_thread(pump))
    while True:
        item = await q.get()
        if item is None:
            break
        yield item


def _last_user_text(messages: list[dict]) -> str:
    """本轮用户输入 = 客户端数组里最后一条 user 消息的文本。

    transport 发的是全量历史，所以必须从后往前找（以前取第一条是 bug）。
    """
    for m in reversed(messages):
        if m.get("role") != "user":
            continue
        for p in m.get("parts", []):
            if isinstance(p, dict) and p.get("type") == "text":
                return p.get("text", "")
    return ""


def _last_user_message_id(messages: list[dict]) -> str:
    """最后一条 user 消息的客户端 id。

    主流设计（vercel/ai-chatbot 的 saveMessages）：消息 id 由客户端生成、
    服务端原样持久化。以前服务端自己另发一个 u_* id，日志里的 id 和前端
    手里的对不上——活动会话里刚发的消息立刻编辑，锚点永远找不到。
    """
    for m in reversed(messages):
        if m.get("role") == "user" and m.get("id"):
            return str(m["id"])
    return ""


def _extract_image_mentions(text: str, workspace: str) -> list[dict]:
    """从用户文本里解析 @路径，把指向图片文件的引用挑出来。

    用户特化（2026-12-01）：主流 dsh 的图片走 composer 附件（image part +
    inputModalities 准入）；用户明确要求"所有文件统一进工作区以 @形式存在，
    图片处理是工具直接读取和 OCR"——所以图片没有独立附件通道，@提及就是
    唯一入口。@引用是普通文件路径的（比如 .md），不在这里处理，模型照常
    用 files_read 读文本。

    路径可能带空格（上传去重生成的 "名字 (1).png"、中文目录），纯
    "直到空白"的切分会截断——所以对每个 @ 起点做多候选贪心：先取到空白，
    再逐个吞掉后续词试拼，命中真实图片文件即停。
    """
    if "@" not in text:
        return []
    base = Path(workspace)
    out: list[dict] = []
    seen: set[str] = set()
    for m in re.finditer(r"@([^\s@]+)", text):
        raw = m.group(1)
        # 贪心扩展：@data/报告 (1).png 这类带空格路径，尝试吞后续 token
        tail_pos = m.end()
        candidates = [raw]
        rest = text[tail_pos:].lstrip().split(" ")
        acc = raw
        for tok in rest[:3]:
            if not tok:
                break
            acc = f"{acc} {tok}"
            candidates.append(acc)
        hit: tuple[Path, tuple[str, str]] | None = None
        for cand in candidates:
            try:
                p = paths.resolve_in(base, cand)
            except Exception:
                continue
            if not p.is_file():
                continue
            sniffed = media.sniff(p.read_bytes()[:32])
            if not sniffed:
                continue  # 不是图片：普通文件，交给 files_read
            hit = (p, sniffed)
            break
        if not hit:
            continue
        p, (media_type, _ext) = hit
        rel = p.relative_to(base).as_posix()
        if rel in seen:
            continue
        seen.add(rel)
        data = p.read_bytes()
        w, h = media.dimensions(data, media_type)
        out.append({
            "image": rel,
            "mediaType": media_type,
            "name": p.name,
            "width": w,
            "height": h,
        })
    return out


# ---------------- 静态前端（可选） ----------------
# 存在 web/out 就由后端托管：单端口、无 CORS、桌面端与容器同构。
# 挂载必须在**所有** API 路由注册之后：Starlette 按注册顺序匹配，
# 先挂 "/" 会把 /api/* 全部吞掉（表现为 POST /api/chat 405）。

def _static_ready() -> bool:
    return Path(settings.static_dir).is_dir()


if _static_ready():
    # C4E 标签路径：同目录挂 /c4e，局域网入口形如 http://<server-ip>:<port>/c4e/
    # （2026-12-02 用户定：给组内一个带 C4E 标签的直链。）注意顺序：Mount 按注册序
    # 匹配，"/c4e" 必须在 "/" 之前，否则被 "/" mount 吞掉后 StaticFiles 找不到
    # out/c4e/ 目录 → 404。
    app.mount("/c4e", StaticFiles(directory=settings.static_dir, html=True), name="ui-c4e")
    app.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="ui")


@app.exception_handler(Exception)
async def on_error(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"error": str(exc)})
