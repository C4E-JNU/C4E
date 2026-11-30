"""用户自定义工具 + 工具开关（"极高的自由度"里最硬的一块）。

主流核对（先说清楚哪些是主流、哪些是我们的特化）
------------------------------------------------
- dsh 的工具是**代码注册**的：`packages/core/tool-registry-native` 是一个 npm 包，
  想加工具就得改代码、重新装包；`tool-registry-ptc` 是另一种"用代码调用工具"的
  注册器。两者都没有"用户在界面里删工具/加工具"的产品能力。
- ZCode 同理：工具由插件提供（packages/plugin-api），UI 里只能看，不能改。
- 结论：**"用户删工具 / 加工具"是我们的特化**，2026-12-01 用户明确要求
  （"删除和修改工具…我想要比 DSH 还自由"）。所以这里不假装对齐主流，而是把
  "改工具"做成声明式配置，并在这段注释与 README 里标注为特化。

两种自由度
----------
1. **关掉某个工具**（`tools.disabled`）：只影响"给模型看什么"，不删除实现。
   关掉的工具连系统提示里的能力说明都不出现，模型也就不会去调——这是"减法"。
   为什么不用删除实现：设置是可回滚的，用户点错了还能开回来。
2. **自定义命令行工具**（`data/tools/*.json`）：名字 / 描述 / 参数 / 命令模板，
   模型看到它就是一个普通工具，执行时走同一条 shell 通道（同样的超时、拒绝列表
   与审批），不会绕开权限守卫。

安全边界
--------
- 自定义工具的名字一律加 `custom__` 前缀，和 `mcp__` 一样是命名空间；权限分类里
  按风险 2 处理（等于"可以执行任意命令"），每次调用都要过审批——不能因为它是
  用户自己写的就默认可信。
- 命令模板只做 `{{参数}}` 文本替换，不拼 shell 的 eval；但整条命令最终仍然交给
  shell 执行，所以审批这一步不能省。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import Field, create_model

from .config import settings
from . import settings_store

PREFIX = "custom__"
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
ARG_RE = re.compile(r"^[a-z][a-z0-9_]{0,20}$")
DEFAULT_TIMEOUT = 60


class ToolError(ValueError):
    """配置不合法：接口层转 400，不写半截文件。"""


def dir_() -> Path:
    p = Path(settings.data_dir) / "tools"
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------------- 开关 ----------------

def disabled() -> set[str]:
    raw = settings_store.get("tools.disabled") or "[]"
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return set()
    return {str(x) for x in items} if isinstance(items, list) else set()


def set_disabled(names: list[str]) -> set[str]:
    clean = sorted({str(n).strip() for n in names if str(n).strip()})
    settings_store.update({"tools.disabled": json.dumps(clean, ensure_ascii=False)})
    return set(clean)


def filter_tools(tools: list) -> list:
    """把被关掉的工具从"给模型的那一份"里摘掉。"""
    off = disabled()
    if not off:
        return tools
    return [t for t in tools if getattr(t, "name", "") not in off]


# ---------------- 自定义工具：读写 ----------------

def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    name = str(data.get("name") or path.stem)
    if not NAME_RE.match(name):
        return None
    args = data.get("args") if isinstance(data.get("args"), list) else []
    return {
        "name": name,
        "label": str(data.get("label") or name),
        "description": str(data.get("description") or "").strip(),
        "command": str(data.get("command") or "").strip(),
        "args": [
            {
                "name": str(a.get("name") or ""),
                "description": str(a.get("description") or ""),
                "required": bool(a.get("required", True)),
            }
            for a in args
            if isinstance(a, dict) and ARG_RE.match(str(a.get("name") or ""))
        ],
        "timeout": int(data.get("timeout") or DEFAULT_TIMEOUT),
        "path": str(path),
    }


def list_custom() -> list[dict[str, Any]]:
    out = []
    for p in sorted(dir_().glob("*.json")):
        item = _read(p)
        if item:
            out.append(item)
    return out


def validate(payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip().lower()
    if not NAME_RE.match(name):
        raise ToolError("工具名只能用小写字母、数字、连字符，2–31 位（如 run-tests）")
    desc = str(payload.get("description") or "").strip()
    if not desc:
        raise ToolError("描述不能为空：模型靠它判断什么时候调用这个工具")
    command = str(payload.get("command") or "").strip()
    if not command:
        raise ToolError("命令不能为空")
    args: list[dict[str, Any]] = []
    for a in payload.get("args") or []:
        if not isinstance(a, dict):
            continue
        an = str(a.get("name") or "").strip()
        if not ARG_RE.match(an):
            raise ToolError(f"参数名不合法：{an or '（空）'}（小写字母开头，可含数字与下划线）")
        args.append({
            "name": an,
            "description": str(a.get("description") or "").strip(),
            "required": bool(a.get("required", True)),
        })
    # 模板里引用了未声明的参数：提前拦住，否则运行时才炸
    for token in re.findall(r"\{\{(\w+)\}\}", command):
        if token not in {a["name"] for a in args}:
            raise ToolError(f"命令里用了 {{{{ {token} }}}}，但参数列表里没有这个参数")
    return {
        "name": name,
        "label": str(payload.get("label") or name).strip(),
        "description": desc[:400],
        "command": command,
        "args": args,
        "timeout": max(1, min(600, int(payload.get("timeout") or DEFAULT_TIMEOUT))),
    }


def save(payload: dict[str, Any]) -> dict[str, Any]:
    item = validate(payload)
    path = dir_() / f"{item['name']}.json"
    path.write_text(json.dumps(item, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return _read(path) or item


def delete(name: str) -> bool:
    if not NAME_RE.match(name):
        raise ToolError("工具名不合法")
    path = dir_() / f"{name}.json"
    if not path.exists():
        return False
    path.unlink()
    # 从禁用名单里也摘掉，避免残留一条指向已删工具的规则
    off = disabled()
    if f"{PREFIX}{name}" in off:
        set_disabled(sorted(off - {f"{PREFIX}{name}"}))
    return True


# ---------------- 自定义工具：执行 ----------------

def _runner(item: dict[str, Any]):
    command_tpl = item["command"]
    timeout = item["timeout"]
    label = item["label"]

    def _call(**kwargs: Any) -> str:
        from . import shell

        values = {k: ("" if v is None else str(v)) for k, v in kwargs.items()}
        cmd = command_tpl
        for k, v in values.items():
            cmd = cmd.replace("{{" + k + "}}", v)
        try:
            result = shell.run(cmd, timeout)
            return shell.format_result(result)
        except Exception as exc:  # noqa: BLE001 - 工具失败要作为结果回给模型
            return f"{label} 执行失败：{exc}"

    return _call


def build_custom_tools() -> list[StructuredTool]:
    out: list[StructuredTool] = []
    for item in list_custom():
        fields: dict[str, Any] = {}
        for a in item["args"]:
            if a["required"]:
                fields[a["name"]] = (str, Field(..., description=a["description"] or a["name"]))
            else:
                fields[a["name"]] = (
                    str | None,
                    Field(None, description=a["description"] or a["name"]),
                )
        try:
            model = create_model(f"{item['name']}_args", **fields)
        except Exception:  # noqa: BLE001 - 保留字/重名不该让整个工具表崩掉
            continue
        fn = _runner(item)
        fn.__name__ = "custom_" + item["name"].replace("-", "_")
        out.append(
            StructuredTool(
                name=f"{PREFIX}{item['name']}",
                description=item["description"],
                args_schema=model,
                func=fn,
                metadata={"custom": True},
            )
        )
    return out


def describe_custom() -> list[dict[str, str]]:
    return [
        {
            "name": f"{PREFIX}{i['name']}",
            "label": i["label"],
            "intent": "terminal",
            "hint": "自定义工具",
            "risk": "2",
            "description": i["description"][:120],
        }
        for i in list_custom()
    ]


def revision() -> str:
    """自定义工具的指纹：改了工具定义，主内核要重建（工具表变了）。"""
    import hashlib

    h = hashlib.sha1()
    for p in sorted(dir_().glob("*.json")):
        try:
            st = p.stat()
            h.update(f"{p.name}|{int(st.st_mtime)}|{st.st_size}".encode())
        except OSError:
            continue
    return h.hexdigest()[:12]


def risk_of(full_name: str) -> int:
    """自定义工具一律按"能执行任意命令"算，审批不能省。"""
    return 2 if full_name.startswith(PREFIX) else 1
