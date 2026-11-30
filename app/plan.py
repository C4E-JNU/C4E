"""计划模式：对照 dsh packages/plan/plan-mode 与 ZCode EnterPlanMode/ExitPlanMode。

主流语义（两家一致）：
- 计划模式 = 权限策略层的只读开关：模型可以读文件、搜索、调研，但一切有副作用的
  工具（写盘/命令/联网提交）被拒绝；
- 模型完成调研后产出计划，exit_plan_mode 必须经用户批准才能退出（dsh 走
  user-questions seam，ZCode 走 permission 策略层，都是"人点头才算数"）；
- 我们没有独立的 plan-mode 策略文件，直接复用权限守卫：判定时查这张表，
  风险 ≥1 的工具一律 deny——把"计划模式"做成主流的权限语义，而不是提示词约定
  （提示词挡不住模型手滑，守卫才挡得住）。
"""
from __future__ import annotations

import threading

# 计划模式按会话记（与权限策略同级；进工具节点的线程都能读到）
_ACTIVE: dict[str, bool] = {}
_LOCK = threading.Lock()


def set_plan(session_id: str, on: bool) -> None:
    if not session_id:
        return
    with _LOCK:
        if on:
            _ACTIVE[session_id] = True
        else:
            _ACTIVE.pop(session_id, None)


def is_active(session_id: str | None) -> bool:
    if not session_id:
        return False
    with _LOCK:
        return bool(_ACTIVE.get(session_id))


# 这两个工具自身不受计划模式限制（否则没法退出）
EXEMPT = {"enter_plan_mode", "exit_plan_mode"}
