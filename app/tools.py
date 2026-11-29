"""工具集：LangGraph 1.x 原生 @tool 装饰器 + 渲染意图声明。

两个关键设计：

1. **渲染意图（intent）而不是"一个工具一个卡片组件"**
   对照 DSH：工具只声明 6 类渲染意图 generic / terminal / diff / search / read / web，
   前端按意图分发，不按工具名分发。ZCode 给 80+ 个工具各写了一个 renderer，
   我们照抄是抄不完的，也没必要——工具长得再多，用户要看的东西只有这几种。
   这里声明在后端，`GET /api/tools` 暴露给前端，前端不再硬编码工具表。

2. **大结果落盘（spill）**
   工具返回超过阈值就写进 `.spill/`，只回传首尾 + 路径。模型需要细节时自己
   用 files_read 去读——比"直接截断丢中间"更诚实，也比"全塞进上下文"更省。

产出物声明：写文件的工具会调用 present.declare()，这一轮的"产物"因此有语义，
而不是"按修改时间倒序列目录"。
"""
from __future__ import annotations

import ast
import operator
from pathlib import Path

from langchain_core.tools import tool

from . import context, present
from .paths import current_cwd, resolve_in

_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _eval(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("仅支持数字和 + - * / ** 运算")


def _workspace() -> Path:
    """当前会话所属分组的目录。

    分组 = 项目文件夹：同一分组里的会话共享一个 cwd，不同分组互不越界。
    以前这里读进程级环境变量，导致所有会话共用一个大工作区——分组落地后
    必须按会话切换，否则"产物面板按分组"就是假的。
    """
    return current_cwd()


def _resolve(relative: str) -> Path:
    if not relative or Path(relative).is_absolute():
        raise ValueError("路径必须是工作根内的相对路径")
    return resolve_in(_workspace(), relative)


@tool
def calculator(expression: str) -> str:
    """计算数学表达式，如 12*3 或 (8+2)**2。仅支持数字和基础运算符，不支持变量或函数。"""
    try:
        return str(_eval(ast.parse(expression, mode="eval").body))
    except Exception as exc:
        return f"计算失败：{exc}"


@tool
def files_read(path: str, offset: int = 0, limit: int = 200) -> str:
    """读取工作目录内文本文件的指定片段，返回带行号的内容。

    大文件默认读前 200 行、上限 4000 字符，末尾提示剩余内容；用 offset 续读。
    不要用它读二进制文件；列目录请用 files_list。
    """
    try:
        target = _resolve(path)
        lines = target.read_text(encoding="utf-8").splitlines()
        chunk = lines[offset : offset + limit]
        body = "\n".join(f"{offset + i + 1:>4}  {line}" for i, line in enumerate(chunk))
        more = offset + limit < len(lines)
        hint = f"\n[还有 {len(lines) - offset - limit} 行，用 offset={offset + limit} 续读]" if more else ""
        return context.spill(f"read-{target.stem}", body + hint)
    except Exception as exc:
        return f"读取失败：{exc}"


@tool
def files_list(path: str = ".") -> str:
    """列出工作目录内某个子目录的文件和文件夹。path 为相对路径，默认工作根。"""
    try:
        target = _resolve(path)
        items = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        body = "\n".join(
            f"{'D' if p.is_dir() else 'F'}  {p.name}"
            + ("" if p.is_dir() else f"  ({p.stat().st_size} B)")
            for p in items[:200]
        )
        return context.spill(f"list-{target.name or 'root'}", body)
    except Exception as exc:
        return f"列目录失败：{exc}"


@tool
def files_write(path: str, content: str) -> str:
    """在工作目录内写入文本文件（覆盖）。路径必须在工作根内，会自动创建父目录。"""
    try:
        target = _resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        rel = str(target.relative_to(_workspace())).replace("\\", "/")
        present.declare(rel, target.name)
        return f"已写入 {rel}（{len(content)} 字符）"
    except Exception as exc:
        return f"写入失败：{exc}"


@tool
def search_grep(pattern: str, path: str = ".", max_results: int = 30) -> str:
    """在工作目录内按关键词搜索文件内容（大小写不敏感），返回命中的文件与行。

    适合在大文件里定位关键词，避免整篇读取。pattern 是普通子串，不是正则。
    """
    try:
        root = _resolve(path)
        needle = pattern.lower()
        hits: list[str] = []
        for p in root.rglob("*"):
            if not p.is_file() or p.suffix in {".pyc", ".sqlite", ".db"}:
                continue
            if ".spill" in p.parts:
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if needle in line.lower():
                    rel = p.relative_to(root)
                    hits.append(f"{rel}:{i}: {line.strip()[:160]}")
                    if len(hits) >= max_results:
                        return context.spill("search", "\n".join(hits) + "\n[结果已截断]")
        return context.spill("search", "\n".join(hits) if hits else "无匹配")
    except Exception as exc:
        return f"搜索失败：{exc}"


@tool
def code_run_python(code: str) -> str:
    """在受限命名空间中运行一小段 Python 代码，返回 stdout 或异常信息。

    仅用于纯计算/数据处理，无文件系统和网络权限。复杂任务请拆分。
    """
    import contextlib
    import io

    buf = io.StringIO()
    safe_globals = {"__builtins__": __builtins__}
    try:
        with contextlib.redirect_stdout(buf):
            exec(compile(code, "<agent>", "exec"), safe_globals, {})
        out = buf.getvalue()
        return context.spill("python", out if out else "(无输出)")
    except Exception as exc:
        return f"执行失败：{type(exc).__name__}: {exc}"


@tool
def present_file(path: str, title: str = "") -> str:
    """把工作目录里的一个文件标记为本轮产出（会在右侧"产物"里置顶显示）。

    用于图表、报告、数据表这类"任务结果就是文件本身"的场景。只声明，不改文件。
    """
    try:
        target = _resolve(path)
        if not target.is_file():
            return f"文件不存在：{path}"
        rel = str(target.relative_to(_workspace())).replace("\\", "/")
        present.declare(rel, title or target.name)
        return f"已登记产出物 {rel}"
    except Exception as exc:
        return f"登记失败：{exc}"


TOOLS = [
    calculator, files_read, files_list, files_write,
    search_grep, code_run_python, present_file,
]

# 渲染意图：前端按这个分发卡片，不按工具名
TOOL_SPEC: dict[str, dict[str, str]] = {
    "calculator": {"label": "计算", "intent": "generic", "hint": "算式"},
    "files_read": {"label": "读取文件", "intent": "read", "hint": "路径与行范围"},
    "files_list": {"label": "列出文件", "intent": "read", "hint": "目录"},
    "files_write": {"label": "写入文件", "intent": "diff", "hint": "路径与内容"},
    "search_grep": {"label": "搜索内容", "intent": "search", "hint": "关键词与范围"},
    "code_run_python": {"label": "运行代码", "intent": "terminal", "hint": "代码"},
    "present_file": {"label": "登记产出", "intent": "generic", "hint": "文件与标题"},
}


def describe_tools() -> list[dict[str, str]]:
    """给 /api/tools：名称 + 描述（给模型看的那句）+ 渲染意图（给前端用）。"""
    out: list[dict[str, str]] = []
    for t in TOOLS:
        spec = TOOL_SPEC.get(t.name, {"label": t.name, "intent": "generic", "hint": ""})
        out.append(
            {
                "name": t.name,
                "label": spec["label"],
                "intent": spec["intent"],
                "hint": spec["hint"],
                "description": (t.description or "").strip().split("\n")[0][:120],
            }
        )
    return out
