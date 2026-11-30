"""自定义子智能体：markdown + frontmatter，字段对齐主流 agent profile。

主流核对（这不是自创格式）：
- ZCode `packages/services/src/subagents/subagentRuntimeConfig.ts` 扫
  `~/.zcode/agents/*.md` 与 `<workspace>/.zcode/agents/*.md`，解析逻辑在
  `packages/shared/src/subagent-profile-parser.ts`：`---` 之间是 frontmatter
  （name / description / tools / disallowedTools / model / maxTurns / color +
  permissionMode），正文是系统提示词。
- Claude Code 的 `.claude/agents/*.md` 同构；本项目照抄这套 schema，用户
  可以直接用编辑器改文件、进 git、发给同事，不需要导出导入。
- 作用域与优先级也照主流：同名的项目级覆盖用户级（ZCode 的 user → project 合并）。

只保留内核真正会执行的字段：
  name / description / tools / disallowedTools / model / maxTurns / color
  + 正文 = 系统提示词
没有落 permissionMode：本项目的权限是按"会话"判定的（app/permissions.py 的
policy_of），子代理与父会话共用同一份策略。写一个不生效的开关就是假按钮，
用户明确要求"按键必须有真实实现"，所以这一项宁可不做。
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import yaml

from .config import settings

# 只读工具集：explore 内置代理的边界，也是自定义代理"只读"档的推荐集合
READ_ONLY = ["calculator", "files_read", "files_list", "search_grep", "web_search", "web_fetch"]

# 内置代理：不可删除，可被同名的用户级/项目级文件覆盖（Claude Code 同规则）
BUILTIN: dict[str, dict[str, Any]] = {
    "general-purpose": {
        "description": "全能子代理：可以读写文件、执行命令、搜索网页",
        "tools": "*",
        "color": "blue",
        "maxTurns": 100,
    },
    "explore": {
        "description": "只读子代理：只能读文件、搜索，不能修改任何东西",
        "tools": READ_ONLY,
        "color": "cyan",
        "maxTurns": 60,
    },
}

COLORS = ["blue", "cyan", "green", "yellow", "orange", "red", "purple", "pink"]

# 名字要能直接当文件名，也要像模型工具参数：小写 + 连字符
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}$")

MAX_TURNS_LIMIT = 300


class AgentError(ValueError):
    """配置不合法：接口层转 400，不把半截配置写进磁盘。"""


# ---------------- 目录 ----------------

def user_dir() -> Path:
    """用户级：跨分组共享，落 data/agents。"""
    p = Path(settings.data_dir) / "agents"
    p.mkdir(parents=True, exist_ok=True)
    return p


def project_dir(group_path: str | Path) -> Path:
    """项目级：跟着分组目录走，落 <分组>/.c4e/agents。"""
    return Path(group_path) / ".c4e" / "agents"


def _files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(p for p in root.glob("*.md") if p.is_file())


# ---------------- 读写 ----------------

def _split(text: str) -> tuple[dict[str, Any], str]:
    """拆 frontmatter 与正文。没有 frontmatter 的文件整篇当正文（宽容读）。"""
    if not text.startswith("---"):
        return {}, text.strip()
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text.strip()
    head = text[3:end].strip()
    body = text[end + 4:].lstrip("\n")
    try:
        meta = yaml.safe_load(head) or {}
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), body.strip()


def _as_list(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str):
        s = v.strip()
        if not s or s == "*":
            return []
        return [x.strip() for x in re.split(r"[,，\s]+", s) if x.strip()]
    return []


def _read(path: Path, scope: str) -> dict[str, Any] | None:
    try:
        meta, body = _split(path.read_text(encoding="utf-8"))
    except OSError:
        return None
    name = str(meta.get("name") or path.stem).strip()
    if not NAME_RE.match(name):
        return None
    tools_raw = meta.get("tools")
    allow_all = tools_raw is None or (isinstance(tools_raw, str) and tools_raw.strip() in ("*", ""))
    return {
        "name": name,
        "description": str(meta.get("description") or "").strip(),
        "prompt": body,
        "scope": scope,
        "builtin": False,
        "tools": "*" if allow_all else _as_list(tools_raw),
        "disallowedTools": _as_list(meta.get("disallowedTools") or meta.get("disallowed_tools")),
        "model": str(meta.get("model") or "").strip(),
        "maxTurns": _int(meta.get("maxTurns") or meta.get("max_turns"), 100),
        "color": str(meta.get("color") or "").strip() or "blue",
        "path": str(path),
        "updatedAt": int(path.stat().st_mtime * 1000) if path.exists() else 0,
    }


def _int(v: Any, default: int) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    return max(1, min(MAX_TURNS_LIMIT, n))


def _builtin(name: str) -> dict[str, Any]:
    spec = BUILTIN[name]
    return {
        "name": name,
        "description": spec["description"],
        "prompt": "",
        "scope": "builtin",
        "builtin": True,
        "tools": spec["tools"],
        "disallowedTools": [],
        "model": "",
        "maxTurns": spec["maxTurns"],
        "color": spec["color"],
        "path": "",
        "updatedAt": 0,
    }


def list_agents(group_path: str | None = None) -> list[dict[str, Any]]:
    """合并三层：内置 → 用户级 → 项目级（同名后者覆盖前者）。

    `overrides` 标出被覆盖的内置项，前端据此显示"内置（已自定义）"。
    """
    merged: dict[str, dict[str, Any]] = {n: _builtin(n) for n in BUILTIN}
    overridden: set[str] = set()
    for scope, root in (("user", user_dir()), ("project", project_dir(group_path) if group_path else None)):
        if root is None:
            continue
        for path in _files(root):
            item = _read(path, scope)
            if not item:
                continue
            if item["name"] in merged:
                overridden.add(item["name"])
            merged[item["name"]] = item
    order = {n: i for i, n in enumerate(BUILTIN)}
    items = sorted(merged.values(), key=lambda a: (order.get(a["name"], 99), a["name"]))
    for a in items:
        a["overrides"] = a["name"] in overridden or (a["builtin"] and a["name"] in overridden)
    return items


def all_profiles() -> dict[str, dict[str, Any]]:
    """所有分组下的代理并集：只用于给模型写 task 工具说明，不参与执行。"""
    out = {n: _builtin(n) for n in BUILTIN}
    for path in _files(user_dir()):
        item = _read(path, "user")
        if item:
            out[item["name"]] = item
    try:
        from . import db  # 延迟导入：db 不该被这个模块拖进启动路径

        for group_path in db.group_paths():
            for path in _files(project_dir(group_path)):
                item = _read(path, "project")
                if item:
                    out[item["name"]] = item
    except Exception:  # noqa: BLE001 - 描述文案取不到时退回内置两种，不影响执行
        pass
    return out


def resolve(name: str, group_path: str | None = None) -> dict[str, Any]:
    """执行时解析：项目级 → 用户级 → 内置。找不到抛 AgentError。"""
    if group_path:
        for path in _files(project_dir(group_path)):
            item = _read(path, "project")
            if item and item["name"] == name:
                return item
    for path in _files(user_dir()):
        item = _read(path, "user")
        if item and item["name"] == name:
            return item
    if name in BUILTIN:
        return _builtin(name)
    raise AgentError(f"没有名为 {name} 的子智能体")


def _dump(item: dict[str, Any]) -> str:
    meta: dict[str, Any] = {
        "name": item["name"],
        "description": item["description"],
        "tools": "*" if item["tools"] == "*" else list(item["tools"]),
        "model": item["model"],
        "maxTurns": item["maxTurns"],
        "color": item["color"],
    }
    if item["disallowedTools"]:
        meta["disallowedTools"] = list(item["disallowedTools"])
    head = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{head}\n---\n\n{item['prompt'].strip()}\n"


def validate(payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip().lower()
    if not NAME_RE.match(name):
        raise AgentError("名字只能用小写字母、数字和连字符，且以字母开头（如 reviewer、data-cleaner）")
    desc = str(payload.get("description") or "").strip()
    if not desc:
        raise AgentError("描述不能为空：模型靠它判断什么时候该派这个子智能体")
    if len(desc) > 500:
        raise AgentError("描述太长了（上限 500 字）")
    tools = payload.get("tools")
    if tools == "*" or tools is None:
        tools = "*"
    elif isinstance(tools, str):
        tools = _as_list(tools)
    else:
        tools = [str(t).strip() for t in tools if str(t).strip()]
    return {
        "name": name,
        "description": desc,
        "prompt": str(payload.get("prompt") or "").strip(),
        "tools": tools,
        "disallowedTools": _as_list(payload.get("disallowedTools")),
        "model": str(payload.get("model") or "").strip(),
        "maxTurns": _int(payload.get("maxTurns"), 100),
        "color": (str(payload.get("color") or "blue").strip()
                  if str(payload.get("color") or "blue").strip() in COLORS else "blue"),
        "scope": "project" if payload.get("scope") == "project" else "user",
    }


def save_agent(payload: dict[str, Any], group_path: str | None = None) -> dict[str, Any]:
    item = validate(payload)
    if item["scope"] == "project" and not group_path:
        raise AgentError("项目级子智能体需要一个分组目录")
    root = user_dir() if item["scope"] == "user" else project_dir(group_path)  # type: ignore[arg-type]
    root.mkdir(parents=True, exist_ok=True)
    old = str(payload.get("previousName") or "").strip().lower()
    if old and old != item["name"]:
        # 改名 = 新文件 + 删旧文件（同名文件就是同一个代理，不能留两份）
        stale = root / f"{old}.md"
        if stale.exists():
            stale.unlink()
    target = root / f"{item['name']}.md"
    target.write_text(_dump(item), encoding="utf-8")
    saved = _read(target, item["scope"]) or item
    return saved


def delete_agent(name: str, scope: str, group_path: str | None = None) -> bool:
    if scope == "builtin":
        raise AgentError("内置子智能体不能删除；想改行为请在同名自定义里覆盖")
    root = user_dir() if scope == "user" else project_dir(group_path or "")
    path = root / f"{name}.md"
    if not path.exists():
        return False
    path.unlink()
    return True


def revision() -> str:
    """配置指纹：设置页里改完代理，主内核要重建（task 工具说明会变）。

    只算路径 + mtime + size，不读内容——每轮对话都会调用一次，必须够便宜。
    """
    h = hashlib.sha1()
    paths: list[Path] = list(_files(user_dir()))
    try:
        from . import db

        for group_path in db.group_paths():
            paths.extend(_files(project_dir(group_path)))
    except Exception:  # noqa: BLE001
        pass
    for p in paths:
        try:
            st = p.stat()
            h.update(f"{p}|{int(st.st_mtime)}|{st.st_size}".encode())
        except OSError:
            continue
    return h.hexdigest()[:16]
