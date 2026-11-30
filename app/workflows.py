"""工作流：把几个"子智能体任务"串成一条可重复执行的流水线。

主流核对（这一段很重要，别把它当成照抄）
--------------------------------------
- dsh 没有"工作流"这个东西：它只有 turn/step 的循环 + 工具，编排靠模型自己决定。
- ZCode 也没有用户可编排的 workflow 产品（它的 sessions 是线性的）。
- 所以"工作流"是**用户特化**（2026-12-01："工作流…我想要比 DSH 还自由"）。

那它和"让模型自己规划"差在哪
--------------------------
模型自己规划是**一次性的**：同样的三步，第二次还会重新想、可能换顺序、可能漏一步。
工作流是**写下来的**：steps 固定、每步一个子代理、每步的产出是下一步的输入。
适合"我每次都这么干"的活（先读需求 → 再改代码 → 最后自测并汇总）。

实现取向
--------
- 落盘 `data/workflows/*.json`，手改也生效（和工作流界面同源）。
- 每步用子代理执行（独立 thread，不污染主对话），只把报告带回来。
- 串行：第 N 步的 prompt 里可以引用 `{{input}}`（用户原始输入）与 `{{prev}}`（上一步报告）。
  不做 DAG/并行——那需要可视编排器，属于下一步；先保证"能跑、结果可查"。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .config import settings

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")


class WorkflowError(ValueError):
    """定义不合法：接口层转 400。"""


def dir_() -> Path:
    p = Path(settings.data_dir) / "workflows"
    p.mkdir(parents=True, exist_ok=True)
    return p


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
    steps = []
    for s in data.get("steps") or []:
        if not isinstance(s, dict):
            continue
        prompt = str(s.get("prompt") or "").strip()
        if not prompt:
            continue
        steps.append({
            "name": str(s.get("name") or f"step-{len(steps) + 1}")[:40],
            "prompt": prompt,
            "agent": str(s.get("agent") or "general-purpose"),
        })
    return {
        "name": name,
        "description": str(data.get("description") or "").strip(),
        "steps": steps,
        "path": str(path),
    }


def list_workflows() -> list[dict[str, Any]]:
    out = []
    for p in sorted(dir_().glob("*.json")):
        item = _read(p)
        if item:
            out.append(item)
    return out


def validate(payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip().lower()
    if not NAME_RE.match(name):
        raise WorkflowError("工作流名只能用小写字母、数字、连字符，2–31 位（如 review-flow）")
    steps = payload.get("steps") or []
    if not isinstance(steps, list) or not steps:
        raise WorkflowError("至少要有一个步骤")
    clean = []
    for i, s in enumerate(steps):
        if not isinstance(s, dict):
            continue
        prompt = str(s.get("prompt") or "").strip()
        if not prompt:
            raise WorkflowError(f"第 {i + 1} 步没有写指令")
        clean.append({
            "name": str(s.get("name") or f"step-{i + 1}")[:40],
            "prompt": prompt,
            "agent": str(s.get("agent") or "general-purpose"),
        })
    if not clean:
        raise WorkflowError("至少要有一个步骤")
    return {
        "name": name,
        "description": str(payload.get("description") or "").strip()[:300],
        "steps": clean,
    }


def save(payload: dict[str, Any]) -> dict[str, Any]:
    item = validate(payload)
    path = dir_() / f"{item['name']}.json"
    path.write_text(json.dumps(item, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return _read(path) or item


def delete(name: str) -> bool:
    if not NAME_RE.match(name):
        raise WorkflowError("工作流名不合法")
    path = dir_() / f"{name}.json"
    if not path.exists():
        return False
    path.unlink()
    return True


def run(name: str, user_input: str = "") -> dict[str, Any]:
    """串行跑一遍。每步一个新子代理，产出传给下一步。

    这里刻意用同步实现：工作流是"点了等结果"的短流程（每步一次模型调用）。
    真要跑几十分钟的流程，应该挂到后台任务（jobs）或自动化调度里，而不是让
    浏览器一直等到超时——那是另一条路径，不在这里假装支持。
    """
    item = next((w for w in list_workflows() if w["name"] == name), None)
    if not item:
        raise WorkflowError(f"没有名为 {name} 的工作流")

    from langchain_core.messages import HumanMessage

    from . import agents_store, settings_store, subagent
    from .agent import build_subagent

    cfg = settings_store.values()
    results: list[dict[str, Any]] = []
    prev = ""
    for i, step in enumerate(item["steps"], 1):
        prompt = step["prompt"].replace("{{input}}", user_input).replace("{{prev}}", prev)
        t0 = time.time()
        try:
            agent = build_subagent(cfg, agents_store.resolve(step["agent"], None))
            out = agent.invoke(
                {"messages": [HumanMessage(prompt)]},
                config={
                    "configurable": {"thread_id": f"wf:{name}:{int(t0)}:{i}"},
                    "recursion_limit": 100,
                },
            )
            msgs = out.get("messages") or []
            text = ""
            for m in reversed(msgs):
                if getattr(m, "type", "") == "ai" and getattr(m, "content", ""):
                    text = m.content if isinstance(m.content, str) else str(m.content)
                    break
            results.append({"name": step["name"], "agent": step["agent"], "ok": True,
                            "output": text, "seconds": round(time.time() - t0, 1)})
            prev = text
        except Exception as exc:  # noqa: BLE001 - 一步失败不该吞掉前面已跑的结果
            results.append({"name": step["name"], "agent": step["agent"], "ok": False,
                            "output": f"失败：{exc}", "seconds": round(time.time() - t0, 1)})
            break
    return {"name": name, "steps": results}
