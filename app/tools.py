"""工具集：LangGraph 1.x 原生 @tool 装饰器 + 渲染意图声明。

三个关键设计：

1. **渲染意图（intent）而不是"一个工具一个卡片组件"**
   对照 DSH：工具只声明 6 类渲染意图 generic / terminal / diff / search / read / web，
   前端按意图分发，不按工具名分发。ZCode 给 80+ 个工具各写了一个 renderer，
   我们照抄是抄不完的，也没必要——工具长得再多，用户要看的东西只有这几种。
   这里声明在后端，`GET /api/tools` 暴露给前端，前端不再硬编码工具表。

2. **大结果落盘（spill）**
   工具返回超过阈值就写进 `.spill/`，只回传首尾 + 路径。模型需要细节时自己
   用 files_read 去读——比"直接截断丢中间"更诚实，也比"全塞进上下文"更省。

3. **权限不写在工具里**
   每个工具只描述"我要做什么"。能不能做、要不要问人，由 permissions.py 的
   守卫中间件统一判定（对照 DSH 的 tools/pre-execute 瀑布）。
   工具自己写 if 判断权限，迟早会漏掉一个。

产出物声明：写文件的工具会调用 present.declare()，这一轮的"产物"因此有语义，
而不是"按修改时间倒序列目录"。
"""
from __future__ import annotations

import ast
import json
import operator
import threading
from pathlib import Path

from langchain_core.tools import tool

from . import computer as _computer_mod
from . import context, docgraph, graph, jobs, library, mcp_tools, permissions, present, shell, skills, web, xwiki
from . import plan as plan_mode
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

# 本轮已经读过的文件：编辑前必须先读（DSH / Claude Code 的 read-before-edit 语义）。
# 不这样做，模型会凭想象改文件，把没看到的内容覆盖掉。
#
# 为什么不用 ContextVar：工具在 LangGraph 的 tool 节点里执行，框架会用
# copy_context() 隔离每次调用，工具内部 set() 的 ContextVar 出了调用就丢了。
# 这里按"会话/工作目录"存一个集合，并用锁保护——同一轮内跨多次工具调用可见。
_READS: dict[str, set[str]] = {}
_READS_LOCK = threading.Lock()


def _read_key() -> str:
    sid = permissions.current_session()
    return sid or str(current_cwd())


def _mark_read(key: str) -> None:
    with _READS_LOCK:
        _READS.setdefault(_read_key(), set()).add(key)


def _require_read(key: str) -> bool:
    with _READS_LOCK:
        return key in _READS.get(_read_key(), set())


def reset_reads() -> None:
    with _READS_LOCK:
        _READS.pop(_read_key(), None)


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


def _allow_absolute() -> bool:
    """只有"完全访问"模式才接受绝对路径；其余模式一律要求相对路径。"""
    return permissions.mode_of(permissions.current_session()) == "danger-full-access"


def _resolve(relative: str) -> Path:
    raw = (relative or "").strip()
    if not raw:
        raise ValueError("路径不能为空")
    if Path(raw).is_absolute():
        if not _allow_absolute():
            raise ValueError("当前权限模式只接受分组目录内的相对路径")
        return Path(raw).expanduser().resolve()
    return resolve_in(_workspace(), raw)


# 读取侧保护：这些文件里通常是凭据，模型不需要看，也不该有机会把它们带进上下文
_SENSITIVE = {
    ".env", ".env.local", ".env.production", ".env.development",
    "id_rsa", "id_ed25519", "credentials.json", "secrets.json",
}


def _sensitive(path: Path) -> bool:
    name = path.name.lower()
    return name in _SENSITIVE or name.endswith((".pem", ".key", ".p12", ".pfx"))


def _display(path: Path) -> str:
    """展示用路径：工作区内给相对路径，工作区外给绝对路径（只可能出现在完全访问模式）。"""
    try:
        return str(path.relative_to(_workspace())).replace("\\", "/")
    except ValueError:
        return str(path)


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
    修改文件前必须先读它（files_edit 会检查）。
    """
    try:
        target = _resolve(path)
        if _sensitive(target):
            return f"拒绝读取 {target.name}：该文件通常包含密钥。需要配置请让用户手动编辑。"
        lines = target.read_text(encoding="utf-8").splitlines()
        chunk = lines[offset : offset + limit]
        body = "\n".join(f"{offset + i + 1:>4}  {line}" for i, line in enumerate(chunk))
        more = offset + limit < len(lines)
        hint = f"\n[还有 {len(lines) - offset - limit} 行，用 offset={offset + limit} 续读]" if more else ""
        _mark_read(_display(target))
        return context.spill(f"read-{target.stem}", body + hint)
    except Exception as exc:
        return f"读取失败：{exc}"


@tool
def read_image(path: str) -> str:
    """读取工作目录内的图片文件（PNG/JPEG/WebP/GIF/BMP）：返回格式、尺寸和 OCR 识别的文字。

    用户特化（2026-12-01）：主流 dsh 的图片走 composer 附件直发模型；用户要求
    "所有文件统一进工作区以 @形式存在，图片处理是工具直接读取和 OCR"——所以
    Agent 看图走本工具。OpenAI-compatible API 的工具结果只收纯文本，这里用
    RapidOCR（延迟加载）提取画面文字；图片里没有文字时如实说明，不编造画面内容。
    """
    try:
        target = _resolve(path)
        if not target.is_file():
            return f"读取失败：{path} 不是文件"
        from app import media as _media  # 延迟导入，避免循环依赖

        data = target.read_bytes()
        sniffed = _media.sniff(data[:32])
        if not sniffed:
            return f"读取失败：{path} 不是图片（magic bytes 不匹配 PNG/JPEG/WebP/GIF/BMP）"
        media_type, _ = sniffed
        w, h = _media.dimensions(data, media_type)
        from app import ocr as _ocr

        text, ok = _ocr.image_to_text(data)
        head = f"图片 {path}（{media_type}，{w}x{h}，{len(data)} 字节）"
        if ok:
            body = text.strip() or "（OCR 没有识别到文字）"
            return f"{head}\nOCR 文字内容：\n{body}"
        return f"{head}\nOCR 不可用（{text}）。画面内容无法转文字，请让用户描述或改用支持视觉的入口。"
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
        rel = _display(target)
        present.declare(rel, target.name)
        return f"已写入 {rel}（{len(content)} 字符）"
    except Exception as exc:
        return f"写入失败：{exc}"


@tool
def files_edit(path: str, old: str, new: str) -> str:
    """把文件里的一段原文替换成新内容。old 必须与文件内容逐字匹配且只出现一次。

    修改前必须先用 files_read 读过这个文件；不确定原文时先读，不要猜。
    """
    try:
        target = _resolve(path)
        key = _display(target)
        if not _require_read(key):
            return f"请先用 files_read 读取 {key}，确认原文后再编辑"
        text = target.read_text(encoding="utf-8")
        hits = text.count(old)
        if hits == 0:
            return "没有找到要替换的原文。先用 files_read 核对空格与缩进。"
        if hits > 1:
            return f"原文出现了 {hits} 次，无法确定改哪一处。请包含更多上下文使其唯一。"
        target.write_text(text.replace(old, new, 1), encoding="utf-8")
        present.declare(key, target.name)
        return f"已修改 {key}（{len(old)} → {len(new)} 字符）"
    except Exception as exc:
        return f"编辑失败：{exc}"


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
            if ".spill" in p.parts or "node_modules" in p.parts or ".git" in p.parts:
                continue
            if _sensitive(p):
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
def shell_run(command: str, timeout: int = 0, run_in_background: bool = False) -> str:
    """在工作目录执行一条 shell 命令，返回退出码与输出。

    适合装依赖、跑测试、git 操作、调用命令行工具。timeout 为 0 表示用设置里的默认值。
    危险命令会被拒绝列表拦下；高风险命令会先请求用户授权。
    长任务（dev server、构建、长测试）传 run_in_background=True：立即返回 job id，
    用 job_output 看增量日志、job_kill 终止——不要在前台傻等到超时。
    """
    if run_in_background:
        r = jobs.start(command)
        if not r.get("ok"):
            return f"启动失败：{r.get('error')}"
        return f"已后台启动 {r['id']}（pid={r['pid']}）：$ {command}\n用 job_output(job_id='{r['id']}') 查看输出，job_kill 终止。"
    result = shell.run(command, timeout or None)
    return shell.format_result(result)


# ---- 后台任务控制三件套（对照 dsh packages/jobs 的 job_list/job_output/job_kill）----

@tool
def job_list() -> str:
    """列出当前会话里的后台任务（运行状态、命令、运行时长、输出行数）。"""
    rows = jobs.list_jobs()
    if not rows:
        return "（当前没有后台任务）"
    lines = []
    for r in rows:
        flag = "运行中" if not r["done"] else ("已终止" if r["killed"] else f"exit={r['exitCode']}")
        lines.append(f"{r['id']}  [{flag}]  {r['seconds']}s  {r['lines']}行  $ {r['command'][:80]}")
    return "\n".join(lines)


@tool
def job_output(job_id: str, tail: int = 80) -> str:
    """查看一个后台任务的输出（默认最后 80 行）。命令是否跑完也在这里看。"""
    r = jobs.output(job_id, max(10, min(tail, 400)))
    if not r.get("ok"):
        return f"{r.get('error')}"
    head = f"{r['id']}  [{r['status']}]  共 {r['totalLines']} 行，显示末尾："
    return f"{head}\n{r['output']}"


@tool
def job_kill(job_id: str) -> str:
    """终止一个还在运行的后台任务（按进程树杀，不留孤儿进程）。"""
    r = jobs.kill(job_id)
    return str(r.get("error") or r.get("result") or r)


@tool
def todo_write(todos: list[dict]) -> str:
    """维护当前任务的待办清单（对照 dsh todo_write / ZCode TodoWrite 的主流语义）。

    收到复杂任务（≥3 步）时先列清单再动手；每完成/开始一项就更新状态。
    todos 每项：{"content": "做什么", "status": "pending|in_progress|completed",
    "activeForm": "进行中显示的说法（可选）"}。
    规则：同时只允许一项 in_progress；已完成项保留在清单里（别删）。
    """
    if not isinstance(todos, list):
        return "参数必须是数组"
    _ALLOWED = {"pending", "in_progress", "completed"}
    cleaned: list[dict] = []
    problems: list[str] = []
    for i, t in enumerate(todos):
        if not isinstance(t, dict) or not str(t.get("content", "")).strip():
            problems.append(f"第 {i + 1} 项缺少 content")
            continue
        status = str(t.get("status") or "pending")
        if status not in _ALLOWED:
            problems.append(f"第 {i + 1} 项 status 非法：{status}")
            continue
        cleaned.append(
            {
                "content": str(t["content"]).strip()[:200],
                "status": status,
                "activeForm": str(t.get("activeForm") or "").strip()[:60],
            }
        )
    if problems:
        return "清单没写进去：" + "；".join(problems)
    running = [t for t in cleaned if t["status"] == "in_progress"]
    if len(running) > 1:
        return (
            "清单没写进去：同时进行中的任务只能有一项，现在是 "
            + "、".join(t["content"] for t in running)
        )
    done = sum(1 for t in cleaned if t["status"] == "completed")
    cur = running[0]["content"] if running else "（无）"
    return f"任务清单已更新：{len(cleaned)} 项，已完成 {done}，进行中：{cur}"


@tool
def files_glob(pattern: str, path: str = ".") -> str:
    """在工作目录内按通配模式找文件，返回按修改时间倒序的路径列表。

    pattern 支持 * 和 **，如 "**/*.py"、"data/*.csv"、"*.md"。
    只知道文件名大概长相时用它，比 files_list 逐层翻目录快得多。
    自动跳过 node_modules / .git / .venv / .spill 这类目录。
    """
    import glob as _glob

    try:
        base = _resolve(path)
        hits: list[tuple[Path, float]] = []
        for p in _glob.glob(str(base / pattern), recursive=True):
            fp = Path(p)
            if not fp.is_file():
                continue
            if any(seg in fp.parts for seg in (".git", ".venv", "node_modules", ".spill", "__pycache__", ".next")):
                continue
            if _sensitive(fp):
                continue
            try:
                hits.append((fp, fp.stat().st_mtime))
            except OSError:
                continue
        hits.sort(key=lambda x: -x[1])
        out = []
        for fp, _mt in hits[:200]:
            rel = fp.relative_to(base) if fp.is_relative_to(base) else fp
            out.append(f"{rel.as_posix()}  ({fp.stat().st_size} B)")
        if len(hits) > 200:
            out.append(f"…（共 {len(hits)} 个，只显示前 200）")
        return context.spill(f"glob-{pattern[:30]}", "\n".join(out) if out else "无匹配文件")
    except Exception as exc:
        return f"查找失败：{exc}"


@tool
def code_run_python(code: str) -> str:
    """在受限命名空间中运行一小段 Python 代码，返回 stdout 或异常信息。

    仅用于纯计算/数据处理，无文件系统和网络权限。复杂任务请用 shell_run 或写文件。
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
def web_search(query: str, max_results: int = 0) -> str:
    """搜索公开网页，返回带标题、URL、摘要的来源列表（JSON）。

    答案里引用来源时保留编号和 URL。max_results 为 0 表示用设置里的默认条数。
    只能搜公开网页；本机文件请用 search_grep。
    """
    try:
        result = web.search(query, max_results or None)
        return json.dumps(result, ensure_ascii=False)
    except web.WebError as exc:
        return json.dumps({"error": str(exc), "code": exc.code}, ensure_ascii=False)
    except Exception as exc:
        return json.dumps({"error": f"搜索失败：{exc}", "code": "WEB_ERROR"}, ensure_ascii=False)


@tool
def web_fetch(url: str) -> str:
    """抓取一个公开网页并返回正文（HTML 已转成纯文本）。

    用于核对搜索结果的原文、读取文档页面。私有/环回地址会被拒绝。
    页面很长时只保留前一部分，重要内容请让用户打开原链接。
    """
    try:
        return web.format_fetch(web.fetch(url))
    except web.WebError as exc:
        return f"抓取失败：{exc}（{exc.code}）"
    except Exception as exc:
        return f"抓取失败：{exc}"


@tool
def load_skill(name: str) -> str:
    """加载一个技能的完整说明书。可用技能清单在系统提示里（只有名字和描述）。

    技能是某个领域的操作手册（如文献整理、图表规范）。执行相关任务前先加载，
    按说明书操作，不要凭想象发挥。
    """
    body = skills.read_skill(name)
    if body is None:
        avail = "、".join(s["name"] for s in skills.list_skills()) or "（当前没有安装任何技能）"
        return f"没有叫「{name}」的技能。可用的技能：{avail}"
    return body or "（这个技能没有正文内容）"


@tool
def enter_plan_mode() -> str:
    """进入计划模式：先只读调研，产出计划，经用户批准后再动手执行。

    复杂任务（改动多个文件、跑命令、影响范围大）建议先进计划模式：读文件、
    搜索、查网页都不受限；写文件和执行命令会被拒绝，直到用户批准你的计划。
    """
    plan_mode.set_plan(permissions.current_session(), True)
    return (
        "已进入计划模式。现在只能做只读调研（files_read/files_list/files_glob/"
        "search_grep/web_search/web_fetch）；写文件与执行命令会被拒绝。"
        "完成调研后，把完整计划用 exit_plan_mode 提交给用户批准。"
    )


@tool
def exit_plan_mode(plan: str) -> str:
    """提交执行计划，请求用户批准。批准后自动退出计划模式，恢复全部工具。

    plan 写清楚：要改哪些文件、跑哪些命令、预期结果与风险。用户批准后才会放行。
    """
    sid = permissions.current_session()
    if not plan_mode.is_active(sid):
        return "当前不在计划模式里，不需要提交计划，直接执行即可。"
    outcome = permissions.request_approval(
        sid, "exit_plan_mode", {"plan": plan}, "请求批准执行计划", ""
    )
    if outcome != "allowed-once":
        return (
            "用户没有批准这份计划（拒绝了或没来得及确认）。"
            "如果用户给了反馈，按反馈调整；然后用 exit_plan_mode 重新提交。"
        )
    plan_mode.set_plan(sid, False)
    return "计划已获用户批准，已退出计划模式，全部工具恢复可用。开始按计划执行。"


@tool
def present_file(path: str, title: str = "") -> str:
    """把工作目录里的一个文件标记为本轮产出（会在右侧"产物"里置顶显示）。

    用于图表、报告、数据表这类"任务结果就是文件本身"的场景。只声明，不改文件。
    """
    try:
        target = _resolve(path)
        if not target.is_file():
            return f"文件不存在：{path}"
        rel = _display(target)
        present.declare(rel, title or target.name)
        return f"已登记产出物 {rel}"
    except Exception as exc:
        return f"登记失败：{exc}"


@tool
def computer(action: str, coordinate: list[int] | None = None, text: str = "",
             scroll_amount: int = 3, duration: float = 0.5) -> str:
    """操控本机电脑（对齐 Anthropic computer use：单工具多 action）。

    action：screenshot（截图+OCR）/ click / double_click / right_click（坐标 [x,y] 像素）/
    type（输入文字）/ key（按键如 enter、ctrl+s）/ scroll（正=上 负=下）/
    move（移动鼠标）/ wait（秒）。坐标基于 screenshot 返回的缩放图（长边 1280）。
    高风险：每次执行需审批；鼠标甩到屏幕左上角可紧急中止。
    """
    import json as _json

    r = _computer_mod.computer(action, coordinate=coordinate, text=text or None,
                               scroll_amount=scroll_amount, duration=duration)
    return _json.dumps(r, ensure_ascii=False)


@tool
def browser(action: str, url: str = "", selector: str = "", text: str = "") -> str:
    """控制 agent 专属的无头 Chromium（Playwright，与主流 browser-use 同方案）。

    action：navigate(url) / click(selector) / type(selector, text) / press(键名) /
    screenshot（截图+OCR）/ content（当前页正文文本，最常用的信息来源）/
    scroll(px) / tabs / select_tab(序号) / close。
    浏览器实例在会话间复用，close 后下次操作会自动重开。
    """
    import json as _json

    r = _computer_mod.browser(action, url=url, selector=selector, text=text)
    return _json.dumps(r, ensure_ascii=False)


TOOLS = [
    calculator, files_read, read_image, files_list, files_glob, files_write, files_edit,
    search_grep, shell_run, code_run_python,
    job_list, job_output, job_kill,
    todo_write,
    load_skill, enter_plan_mode, exit_plan_mode,
    web_search, web_fetch, present_file,
    # 知识图谱（TruthCross）：只读查询工具，定义在 graph.py，这里并入同一张工具表
    *graph.TOOLS,
    # 共享资料库（文件夹树，搬自老项目）与 XWiki 客户端（实验室 wiki）
    *library.TOOLS,
    *xwiki.TOOLS,
    # 图谱库（文档图谱）：文档=节点、受控词表、自动织边
    *docgraph.TOOLS,
    # 浏览器控制 + 电脑操控（对齐主流 computer use；风险 1/2 见 permissions.RISK）
    browser, computer,
]

# 渲染意图：前端按这个分发卡片，不按工具名
TOOL_SPEC: dict[str, dict[str, str]] = {
    "calculator": {"label": "计算", "intent": "generic", "hint": "算式"},
    "computer": {"label": "电脑操控", "intent": "terminal", "hint": "action"},
    "browser": {"label": "浏览器", "intent": "generic", "hint": "action"},
    "files_read": {"label": "读取文件", "intent": "read", "hint": "路径与行范围"},
    "read_image": {"label": "读取图片", "intent": "read", "hint": "图片路径"},
    "files_list": {"label": "列出文件", "intent": "read", "hint": "目录"},
    "files_glob": {"label": "按模式找文件", "intent": "search", "hint": "通配模式"},
    "files_write": {"label": "写入文件", "intent": "diff", "hint": "路径与内容"},
    "files_edit": {"label": "编辑文件", "intent": "diff", "hint": "原文与新内容"},
    "search_grep": {"label": "搜索内容", "intent": "search", "hint": "关键词与范围"},
    "shell_run": {"label": "运行命令", "intent": "terminal", "hint": "命令"},
    "code_run_python": {"label": "运行代码", "intent": "terminal", "hint": "代码"},
    "job_list": {"label": "后台任务列表", "intent": "terminal", "hint": ""},
    "job_output": {"label": "后台任务输出", "intent": "terminal", "hint": "任务 id"},
    "job_kill": {"label": "终止后台任务", "intent": "terminal", "hint": "任务 id"},
    "todo_write": {"label": "更新任务清单", "intent": "todo", "hint": "待办与状态"},
    "load_skill": {"label": "加载技能", "intent": "read", "hint": "技能名"},
    "enter_plan_mode": {"label": "进入计划模式", "intent": "generic", "hint": ""},
    "exit_plan_mode": {"label": "提交计划", "intent": "generic", "hint": "计划全文"},
    "web_search": {"label": "搜索网页", "intent": "web", "hint": "搜索词与来源"},
    "web_fetch": {"label": "抓取网页", "intent": "web", "hint": "URL 与正文"},
    "present_file": {"label": "登记产出", "intent": "generic", "hint": "文件与标题"},
}


def describe_tools() -> list[dict[str, str]]:
    """给 /api/tools：名称 + 描述（给模型看的那句）+ 渲染意图（给前端用）+ 风险等级。

    MCP 工具也在这里列出来：卡片要显示"来自哪个服务器"，前端不该靠猜名字。
    """
    out: list[dict[str, str]] = []
    for t in TOOLS:
        # 图谱 / 资料库 / XWiki 的渲染意图在各自模块里声明（模块内聚），这里合并查找
        spec = (TOOL_SPEC.get(t.name) or graph.SPEC.get(t.name)
                or library.SPEC.get(t.name) or xwiki.SPEC.get(t.name)
                or docgraph.SPEC.get(t.name) or {
            "label": t.name, "intent": "generic", "hint": ""})
        out.append(
            {
                "name": t.name,
                "label": spec["label"],
                "intent": spec["intent"],
                "hint": spec["hint"],
                "risk": str(permissions.classify(t.name)),
                "description": (t.description or "").strip().split("\n")[0][:120],
            }
        )
    # 子智能体：开关关掉时前端就不渲染这张卡（后端同样不注册，见 agent.build_agent）
    from . import subagent
    decl = subagent.describe_task_tool()
    if decl:
        out.append(decl)
    out.extend(mcp_tools.describe_mcp_tools())
    return out
