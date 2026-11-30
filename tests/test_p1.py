"""P1 批次测试：检查点/回滚、Skills、Plan 模式、计划模式权限拦截。

参照来源（主流核对结论，全部为共性能力）：
- 检查点/回滚：ZCode gitCheckpointService + runtime rewind（消息+文件同刀还原）、
  dsh session-checkpoint-policy
- Skills：dsh packages/skill（SKILL.md frontmatter + 单层发现 + 按需加载）、
  ZCode skillsService（三作用域，这里收敛为工作区+全局两作用域）
- Plan 模式：dsh plan-mode（exit_plan_mode 需用户批准）、ZCode EnterPlanMode/
  ExitPlanMode（策略层只读开关）
"""
import json
import zipfile
from pathlib import Path

import pytest

from app import checkpoints, events, plan, permissions, skills
from app.config import settings
from app.db import create_session, ensure_default_group
from app.tools import enter_plan_mode, exit_plan_mode, load_skill


def _setup(monkeypatch, tmp_path):
    """隔离 sqlite / workspace / 检查点目录，返回 (db, 会话id)。"""
    from app import db as db_mod

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "p1.sqlite"))
    monkeypatch.setattr(settings, "workspace", str(tmp_path / "ws"))
    db = db_mod
    db.init_db()
    group = ensure_default_group()
    # 工作区目录要真实存在：checkpoints.capture 对不存在的 cwd 静默返回 None
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    sid = create_session(title="P1", workspace=group["path"], group_id=group["id"])["id"]
    return db, sid


# ---------------- Skills ----------------

def _mk_skill(root: Path, name: str, description: str, body: str = "步骤……") -> None:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n", encoding="utf-8"
    )


def test_skill_discovery_and_read(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    ws_skills = tmp_path / "ws" / ".c4e" / "skills"
    data_skills = tmp_path / "p1.sqlite.parent"  # 占位，真正全局目录按 sqlite 路径推
    _mk_skill(ws_skills, "文献整理", "把 PDF 摘要整理成表格")
    # 全局作用域：sqlite 在 tmp_path/p1.sqlite → 全局技能目录 = tmp_path/skills
    _mk_skill(tmp_path / "skills", "全局技能", "跨项目可用")

    found = {s["name"] for s in skills.list_skills()}
    assert "文献整理" in found and "全局技能" in found
    sec = skills.prompt_section()
    assert "load_skill" in sec and "把 PDF 摘要整理成表格" in sec
    body = skills.read_skill("文献整理")
    assert body is not None and "步骤" in body
    assert skills.read_skill("不存在") is None


def test_load_skill_tool(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    _mk_skill(tmp_path / "ws" / ".c4e" / "skills", "图表规范", "配色与字号", body="配色：主色用品牌蓝，辅助色用中性灰。")
    ok = load_skill.invoke({"name": "图表规范"})
    assert "配色" in ok
    bad = load_skill.invoke({"name": "不存在"})
    assert "没有叫" in bad


# ---------------- Plan 模式 ----------------

def test_plan_mode_blocks_write_but_allows_read(monkeypatch, tmp_path):
    db, sid = _setup(monkeypatch, tmp_path)
    plan.set_plan(sid, True)
    try:
        v, reason = permissions.evaluate(sid, "files_write", {"path": "a.txt"})
        assert v == "deny" and "计划模式" in reason
        v, _ = permissions.evaluate(sid, "shell_run")
        assert v == "deny"
        v, _ = permissions.evaluate(sid, "files_read")
        assert v == "allow"
        # 白名单也拦：计划模式是硬边界
        permissions.set_policy(sid, allow_tools=["files_write"])
        v, _ = permissions.evaluate(sid, "files_write", {"path": "a.txt"})
        assert v == "deny"
    finally:
        plan.set_plan(sid, False)
    v, _ = permissions.evaluate(sid, "files_write", {"path": "a.txt"})
    assert v == "allow"


def test_plan_mode_roundtrip_tools(monkeypatch, tmp_path):
    db, sid = _setup(monkeypatch, tmp_path)
    from app import paths as paths_mod
    from app import settings_store

    # 审批超时压到 1s：测试里没人点"批准"，走 fail-closed 拒绝分支
    monkeypatch.setitem(settings_store.DEFAULTS, "perm.timeout", 1)
    token = paths_mod.set_cwd(tmp_path / "ws")
    # enter/exit_plan_mode 通过 permissions.current_session()（ContextVar）定位会话
    sess_token = permissions.set_session(sid)
    try:
        out = enter_plan_mode.invoke({})
        assert "计划模式" in out
        assert plan.is_active(sid)
        # exit_plan_mode 需要用户批准：没人批 → 超时拒绝，仍是计划模式
        out = exit_plan_mode.invoke({"plan": "1. 改 a.txt"})
        assert "没有批准" in out
        assert plan.is_active(sid)
    finally:
        plan.set_plan(sid, False)
        paths_mod.reset_cwd(token)
        permissions.reset_session(sess_token)


# ---------------- 检查点 / 回滚 ----------------

def test_checkpoint_capture_and_restore(monkeypatch, tmp_path):
    db, sid = _setup(monkeypatch, tmp_path)
    ws = tmp_path / "ws"
    (ws / "keep.txt").write_text("v1", encoding="utf-8")
    (ws / "later.txt").write_text("later", encoding="utf-8")

    # 第一轮开始前只有 keep.txt：把 later.txt 拿掉再捕获
    (ws / "later.txt").unlink()
    z = checkpoints.capture(sid, ws, "turn_1")
    assert z and z.is_file()
    (ws / "keep.txt").write_text("v2", encoding="utf-8")
    (ws / "later.txt").write_text("later", encoding="utf-8")

    r = checkpoints.restore(sid, ws, "turn_1")
    assert r["ok"] and r["restored"] >= 1 and r["removed"] >= 1
    assert (ws / "keep.txt").read_text(encoding="utf-8") == "v1"
    assert not (ws / "later.txt").exists()


def test_checkpoint_prune_and_delete(monkeypatch, tmp_path):
    db, sid = _setup(monkeypatch, tmp_path)
    ws = tmp_path / "ws"
    for i in range(35):
        checkpoints.capture(sid, ws, f"t{i:03d}")
    # prune 在 capture 内部执行，KEEP=30
    assert len(list(checkpoints._root(sid).glob("*.zip"))) == 30
    checkpoints.delete_session(sid)
    assert not checkpoints._root(sid).exists() or not list(checkpoints._root(sid).glob("*.zip"))


def test_rewind_endpoint_restores_files_and_log(monkeypatch, tmp_path):
    """端到端（不走模型）：两轮对话 + 文件改动 → 回滚到第一问 → 日志只剩一轮、文件还原。"""
    from fastapi.testclient import TestClient

    from api.main import app

    client = TestClient(app)

    db, sid = _setup(monkeypatch, tmp_path)
    # 会话的 workspace 是默认分组的平级目录（不是 workspace 根）：
    # rewind 按会话 DB 里的 workspace 还原，文件必须写在这里
    ws = Path(db.get_session(sid)["workspace"])
    t1 = events.begin_turn(sid, "第一问：写报告")
    (ws / "report.md").write_text("报告内容", encoding="utf-8")
    events.append(sid, t1["turnId"], events.PART_TEXT, {"partId": "p1", "text": "写好了"})
    events.end_turn(sid, t1["turnId"], "ok", 100)
    t2 = events.begin_turn(sid, "第二问：加一章")
    (ws / "extra.md").write_text("第二章", encoding="utf-8")
    events.append(sid, t2["turnId"], events.PART_TEXT, {"partId": "p2", "text": "加好了"})
    events.end_turn(sid, t2["turnId"], "ok", 100)

    # 每轮的快照在真实流程里是"轮前"状态：手动补一份第一轮的快照（当时没有 extra.md）
    (ws / "extra.md").unlink()
    checkpoints.capture(sid, ws, t1["turnId"])
    (ws / "extra.md").write_text("第二章", encoding="utf-8")

    r = client.post(f"/api/sessions/{sid}/rewind", json={"messageId": t1["messageId"]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] and d["files"]["restored"] >= 1

    # 日志：只剩第一问的 turn/start（assistant 回复与第二轮被截断）
    msgs = events.derive_messages(sid)
    assert len(msgs) == 1 and msgs[0]["role"] == "user"
    assert msgs[0]["parts"][0]["text"] == "第一问：写报告"
    # 文件：第一问的产物被还原掉，extra.md 删除
    assert (ws / "report.md").read_text(encoding="utf-8") == "报告内容"
    assert not (ws / "extra.md").exists()
    # 会话不再标"运行中"
    assert sid not in db.running_sessions()
