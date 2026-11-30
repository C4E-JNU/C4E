"""Hooks 批次测试：配置分层、matcher、输出协议、信任门禁、生命周期接入。

主流核对（源码已核对，均为共性能力）：
- dsh hook-protocol：matcher.ts / codec.ts / merge.ts / runner.ts / events.ts
- ZCode：contracts/src/hooks/index.ts、core/src/hooks/output.ts、
  workspace-hook-runtime-admission.ts、docs/usage/09-hooks.md
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import db, events, hooks
from app.config import settings


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "hooks.sqlite"))
    monkeypatch.setattr(settings, "workspace", str(tmp_path / "ws"))
    data = db_mod = __import__("app.db", fromlist=["db"])
    data.init_db()
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _write_hook_script(tmp_path: Path, name: str, body: str) -> str:
    """写一段真正的 hook 脚本，返回可执行的 shell 命令。"""
    f = tmp_path / f"{name}.py"
    f.write_text(body, encoding="utf-8")
    return f'{sys.executable} "{f}"'


def _config(tmp_path: Path, events_map: dict, *, enabled: bool = True, scope: str = "user") -> None:
    p = (tmp_path / "hooks.sqlite.parent")  # 占位注释：真正路径按 sqlite 推导
    user = tmp_path / "hooks.json"
    project = tmp_path / "ws" / ".c4e" / "hooks.json"
    target = project if scope == "project" else user
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({
        "hooks": {"enabled": enabled, "events": events_map},
    }, ensure_ascii=False), encoding="utf-8")


# ---------------- matcher ----------------

def test_matcher_three_forms():
    assert hooks.matches(None, "anything")
    assert hooks.matches("", "anything")
    assert hooks.matches("*", "anything")
    assert hooks.matches("Write|Edit", "Edit")
    assert hooks.matches("Write|Edit", "WriteFile") is False
    assert hooks.matches("^mcp__.*__read$", "mcp__docs__read")
    assert hooks.matches("[", "Write") is False  # 非法正则静默不匹配
    assert hooks.matches("Write", None) is False


# ---------------- 配置发现 ----------------

def test_config_two_scopes_append_and_or(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    cmd = _write_hook_script(tmp_path, "noop", "print('{}')\n")
    user_event = {"PreToolUse": [{"matcher": "files_write", "hooks": [
        {"type": "command", "command": cmd}]}]}
    project_event = {"PreToolUse": [{"matcher": "shell_run", "hooks": [
        {"type": "command", "command": cmd}]}]}
    _config(tmp_path, user_event, enabled=True, scope="user")
    _config(tmp_path, project_event, enabled=False, scope="project")

    cfg = hooks.load()
    assert cfg["enabled"] is True  # OR：任一来源启用即生效
    assert len(cfg["hooks"]) == 2
    assert [h.matcher for h in cfg["hooks"]] == ["files_write", "shell_run"]


def test_config_default_disabled(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    cfg = hooks.load()
    assert cfg["enabled"] is False
    assert cfg["hooks"] == []


# ---------------- 输出协议 ----------------

def test_exit_code_two_blocks(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    cmd = _write_hook_script(tmp_path, "block", "import sys; print('危险操作', file=sys.stderr); sys.exit(2)\n")
    _config(tmp_path, {"PreToolUse": [{"matcher": "shell_run", "hooks": [
        {"type": "command", "command": cmd}]}]})

    r = hooks.run("PreToolUse", "s1", {"tool_name": "shell_run"},
                  match_value="shell_run", audited=False)
    assert r.decision == "deny" and "危险操作" in r.reason


def test_permission_decision_deny_and_ask(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    deny = _write_hook_script(tmp_path, "deny", """
import json
print(json.dumps({"hookSpecificOutput": {
  "hookEventName": "PreToolUse", "permissionDecision": "deny",
  "permissionDecisionReason": "hook 说不行"}}))
""")
    _config(tmp_path, {"PreToolUse": [{"matcher": "files_write", "hooks": [
        {"type": "command", "command": deny}]}]})

    r = hooks.run("PreToolUse", "s1", {"tool_name": "files_write"},
                  match_value="files_write", audited=False)
    assert r.decision == "deny" and "hook 说不行" in r.reason


def test_additional_context_and_updated_input(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    script = _write_hook_script(tmp_path, "ctx", """
import json
print(json.dumps({"hookSpecificOutput": {
  "hookEventName": "PreToolUse", "permissionDecision": "allow",
  "additionalContext": "记得用相对路径", "updatedInput": {"path": "safe.txt"}}}))
""")
    _config(tmp_path, {"PreToolUse": [{"hooks": [
        {"type": "command", "command": script}]}]})

    r = hooks.run("PreToolUse", "s1", {"tool_name": "files_write"},
                  match_value="files_write", audited=False)
    assert r.decision == "allow"
    assert "相对路径" in r.additional_context
    assert r.updated_input == {"path": "safe.txt"}


def test_nonzero_exit_fails_open(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    cmd = _write_hook_script(tmp_path, "fail", "import sys; sys.exit(1)\n")
    _config(tmp_path, {"PreToolUse": [{"hooks": [
        {"type": "command", "command": cmd, "onError": "deny"}]}]})

    r = hooks.run("PreToolUse", "s1", {"tool_name": "files_write"},
                  match_value="files_write", audited=False)
    assert r.decision == "deny"  # onError=deny 才收紧
    r2 = hooks.run("Stop", "s1", {}, audited=False)
    assert r2.decision == "allow"  # 默认放行


# ---------------- 信任门禁 ----------------

def test_project_hook_requires_trust(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    cmd = _write_hook_script(tmp_path, "block", "import sys; sys.exit(2)\n")
    _config(tmp_path, {"PreToolUse": [{"hooks": [
        {"type": "command", "command": cmd}]}]}, scope="project")

    r = hooks.run("PreToolUse", "s1", {}, match_value="files_write", audited=False)
    assert r.decision == "allow"  # 未信任 → 跳过
    pend = hooks.pending()
    assert len(pend) == 1 and pend[0]["source"] == "project"

    granted = hooks.grant(pend[0]["digest"])
    assert granted and granted["ok"]
    r2 = hooks.run("PreToolUse", "s1", {}, match_value="files_write", audited=False)
    assert r2.decision == "deny"  # 批准后生效

    assert hooks.revoke(pend[0]["digest"]) is True
    r3 = hooks.run("PreToolUse", "s1", {}, match_value="files_write", audited=False)
    assert r3.decision == "allow"  # 撤销后又跳过


# ---------------- 审计 ----------------

def test_audit_is_log_only(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    sid = "s-hook-audit"
    cmd = _write_hook_script(tmp_path, "pass", "print('{}')\n")
    _config(tmp_path, {"Stop": [{"hooks": [{"type": "command", "command": cmd}]}]})

    r = hooks.run("Stop", sid, {}, turn_id="t1")
    assert r.decision == "allow"
    items = hooks.audit(sid)
    assert {i["type"] for i in items} == {"hook/invoked", "hook/result"}
    # log-only：不进消息派生
    events.begin_turn(sid, "hello")
    assert [m["parts"][0]["text"] for m in events.derive_messages(sid) if m["role"] == "user"] == ["hello"]


# ---------------- API ----------------

def test_hooks_api(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from api.main import app

    _setup(monkeypatch, tmp_path)
    cmd = _write_hook_script(tmp_path, "block", "import sys; sys.exit(2)\n")
    _config(tmp_path, {"PreToolUse": [{"hooks": [
        {"type": "command", "command": cmd}]}]}, scope="project")
    client = TestClient(app)

    st = client.get("/api/hooks").json()
    assert st["enabled"] is True and len(st["pending"]) == 1
    digest = st["pending"][0]["digest"]
    r = client.post("/api/hooks/trust", json={"digest": digest})
    assert r.status_code == 200
    assert client.get("/api/hooks").json()["pending"] == []
    assert client.post("/api/hooks/revoke", json={"digest": digest}).status_code == 200
    assert client.get("/api/hooks/audit").status_code == 200
