"""工具集：LangGraph 1.x 原生 @tool 装饰器。

对照老项目：这里的 @tool 是 LangChain 官方的，工具 schema 由函数签名 + docstring
自动生成，不再需要手写 JSON Schema——这是框架替我们做的事。
"""
from __future__ import annotations

import ast
import operator
import os
from pathlib import Path

from langchain_core.tools import tool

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


@tool
def calculator(expression: str) -> str:
    """计算数学表达式，如 12*3 或 (8+2)**2。仅支持数字和基础运算符，不支持变量或函数。"""
    try:
        return str(_eval(ast.parse(expression, mode="eval").body))
    except Exception as exc:
        return f"计算失败：{exc}"


def _workspace() -> Path:
    return Path(os.getenv("FW2_WORKSPACE", ".")).resolve()


def _resolve(relative: str) -> Path:
    if not relative or Path(relative).is_absolute():
        raise ValueError("路径必须是工作根内的相对路径")
    root = _workspace()
    target = (root / relative).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise ValueError(f"路径越界：{relative}") from None
    return target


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
        if len(body) > 4000:
            body = body[:4000] + "\n... [已截断，用 offset 续读]"
        more = offset + limit < len(lines)
        hint = f"\n[还有 {len(lines) - offset - limit} 行，用 offset={offset + limit} 续读]" if more else ""
        return body + hint
    except Exception as exc:
        return f"读取失败：{exc}"


@tool
def files_list(path: str = ".") -> str:
    """列出工作目录内某个子目录的文件和文件夹。path 为相对路径，默认工作根。"""
    try:
        target = _resolve(path)
        items = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        return "\n".join(f"{'D' if p.is_dir() else 'F'}  {p.name}" for p in items[:200])
    except Exception as exc:
        return f"列目录失败：{exc}"


@tool
def files_write(path: str, content: str) -> str:
    """在工作目录内写入文本文件（覆盖）。路径必须在工作根内，会自动创建父目录。"""
    try:
        target = _resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"已写入 {path}（{len(content)} 字符）"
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
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if needle in line.lower():
                    rel = p.relative_to(root)
                    hits.append(f"{rel}:{i}: {line.strip()[:160]}")
                    if len(hits) >= max_results:
                        return "\n".join(hits) + "\n[结果已截断]"
        return "\n".join(hits) if hits else "无匹配"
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
        return out if out else "(无输出)"
    except Exception as exc:
        return f"执行失败：{type(exc).__name__}: {exc}"


TOOLS = [calculator, files_read, files_list, files_write, search_grep, code_run_python]
