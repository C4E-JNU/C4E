"""把 MCP 工具平铺成 LangChain 工具：模型看到的是原生工具，不是"再套一层"。

要点
----
1. **每个 MCP 工具一个 LangChain 工具**，名字 `mcp__<server>__<tool>`。
   主流（Claude Code / Cursor / WorkBuddy）都是平铺，不是给模型一个
   `use_mcp(server, tool, args)` 的万能入口——那样模型要自己记参数格式，失败率高。
2. **参数 schema 从 MCP 的 inputSchema 转成 pydantic 模型**，模型因此能看到真实的
   参数名、类型、必填项和描述；这也是 MCP 相比"手写工具"的核心价值。
3. 转换是"尽力而为"：认不出的类型退化成 Any，宁可少校验也不要因此丢掉工具。
"""
from __future__ import annotations

import json
from typing import Any, Optional

from langchain_core.tools import StructuredTool
from pydantic import Field, create_model

from . import mcp


def _py_type(spec: dict[str, Any]) -> Any:
    t = spec.get("type")
    if isinstance(t, list):  # ["string", "null"] 这种
        t = next((x for x in t if x != "null"), "string")
    if t == "string":
        return str
    if t == "integer":
        return int
    if t == "number":
        return float
    if t == "boolean":
        return bool
    if t == "array":
        item = spec.get("items") or {}
        if isinstance(item, dict) and item:
            return list[_py_type(item)]
        return list[Any]
    if t == "object":
        return dict[str, Any]
    return Any


def _args_model(name: str, schema: dict[str, Any]) -> type:
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict) or not props:
        return create_model(f"{name}_args")  # 无参工具
    required = set(schema.get("required") or [])
    fields: dict[str, Any] = {}
    for key, spec in props.items():
        spec = spec if isinstance(spec, dict) else {}
        py = _py_type(spec)
        desc = str(spec.get("description") or "").strip()[:240]
        if key in required:
            fields[key] = (py, Field(..., description=desc))
        else:
            default = spec.get("default", None)
            if default is not None and not isinstance(default, (dict, list)):
                fields[key] = (Optional[py], Field(default, description=desc))
            else:
                fields[key] = (Optional[py], Field(None, description=desc))
    try:
        return create_model(f"{name}_args", **fields)
    except Exception:
        # 极端 schema（重名、保留字）不该让整个服务器掉线
        return create_model(f"{name}_args", **{"arguments": (Optional[dict[str, Any]], Field(None, description="原始参数对象"))})


def _describe(info: mcp.ToolInfo, server: str) -> str:
    text = (info.description or info.title or info.name).strip()
    head = text.split("\n")[0][:300]
    return f"[MCP · {server}] {head}"


def build_mcp_tools() -> list[StructuredTool]:
    """把当前所有 ready 的 MCP 服务器的工具变成 LangChain 工具。"""
    out: list[StructuredTool] = []
    for server, info in mcp.manager.all_tools():
        full = mcp.tool_name(server, info.name)
        args_model = _args_model(full, info.schema or {})
        out.append(
            StructuredTool(
                name=full,
                description=_describe(info, server),
                args_schema=args_model,
                func=_caller(server, info.name),
                metadata={"mcp_server": server, "mcp_tool": info.name},
            )
        )
    return out


def _caller(server: str, tool: str):
    """闭包要钉住 server/tool，不能在循环里被后一轮覆盖。"""

    def _call(**kwargs: Any) -> str:
        # pydantic 校验过的参数里省略项是 None：MCP 侧要的是"没传"，不是 null
        args = {k: v for k, v in kwargs.items() if v is not None}
        try:
            return mcp.manager.call(server, tool, args)
        except Exception as exc:  # 工具失败要作为结果回给模型，而不是炸掉这一轮
            return f"MCP 调用失败：{exc}"

    _call.__name__ = f"mcp_{server}_{tool}".replace("-", "_")
    return _call


def describe_mcp_tools() -> list[dict[str, str]]:
    """给 /api/tools：让前端卡片能显示"来自哪个 MCP 服务器"。"""
    out: list[dict[str, str]] = []
    for server, info in mcp.manager.all_tools():
        out.append(
            {
                "name": mcp.tool_name(server, info.name),
                "label": info.title or info.name,
                "intent": "mcp",
                "hint": f"MCP · {server}",
                "risk": str(mcp.manager.risk_of(mcp.tool_name(server, info.name))),
                "description": (info.description or "").strip().split("\n")[0][:120],
            }
        )
    return out


def dump_schema(server: str, info: mcp.ToolInfo) -> str:
    return json.dumps(info.schema or {}, ensure_ascii=False)
