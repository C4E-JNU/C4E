"""账户 / 悬浮窗背后的工具开关 / 技能增删 / 工作流：本轮"自由度"四条主线。

主流核对结论（写在这里，免得以后把特化当成主流）：
- 账户：ZCode 有 OAuth 账号（`packages/ui/src/hooks/useOAuth.ts`），但只服务订阅与
  云能力，**不登录也能用本地 Agent**；dsh 完全没有账号。所以这里把"必须登录"
  做成开关，默认关——注册登录是能力，不是门槛。
- 工具删改 / 技能增删 / 工作流：dsh 与 ZCode **都没有**用户在界面里改这些的产品
  能力（工具是 npm 包代码注册，skills 只能读）。这三块是用户明确要求的特化。
- 本文件只测"写得进去、读得回来、边界拦住"，不测真实模型：
  真正跑一遍模型的那条链路在 test_subagent / 端到端里覆盖。
"""
from pathlib import Path

import pytest

from app import auth, custom_tools, settings_store, skills, workflows
from app.config import settings


@pytest.fixture()
def box(tmp_path, monkeypatch):
    """一套完全隔离的落盘：sqlite / data / workspace 全在 tmp 下。

    不能省这个 fixture：auth 建表在 sqlite，技能全局作用域在 sqlite 同级目录，
    自定义工具与工作流在 data_dir——任何一个漏了都会往真实 data/ 里写脏数据。
    """
    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "box.sqlite"))
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "workspace", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    from app import db as db_mod

    db_mod.init_db()
    return tmp_path


# ---------------- 账户 ----------------

def test_register_login_roundtrip(box):
    user, token = auth.register("Chen_1", "c4e-pass-1", display="陈工")
    assert user["name"] == "chen_1"          # 账号名统一小写
    assert user["display"] == "陈工"
    assert auth.user_of(token)["id"] == user["id"]

    # 口令不能明文落库：库里只应见到 pbkdf2$轮数$salt$hash
    import sqlite3

    conn = sqlite3.connect(settings.sqlite_path)
    stored = conn.execute("SELECT pwd FROM users").fetchone()[0]
    conn.close()
    assert stored.startswith("pbkdf2$120000$") and "c4e-pass-1" not in stored

    got, token2 = auth.login("chen_1", "c4e-pass-1")
    assert got["id"] == user["id"] and token2 != token


def test_login_wrong_password_is_same_error(box):
    auth.register("chen", "c4e-pass-1")
    # 不区分"用户不存在"和"密码错"：否则可以枚举账号
    with pytest.raises(auth.AuthError, match="账号名或密码不对"):
        auth.login("chen", "wrong-pass")
    with pytest.raises(auth.AuthError, match="账号名或密码不对"):
        auth.login("nobody", "c4e-pass-1")


def test_register_rejects_duplicate_and_bad_input(box):
    auth.register("chen", "c4e-pass-1")
    with pytest.raises(auth.AuthError, match="占用"):
        auth.register("chen", "c4e-pass-2")
    with pytest.raises(auth.AuthError):
        auth.register("c", "c4e-pass-1")            # 太短
    with pytest.raises(auth.AuthError):
        auth.register("1chen", "c4e-pass-1")        # 数字开头
    with pytest.raises(auth.AuthError, match="至少"):
        auth.register("other", "123")               # 口令太短


def test_logout_and_expired_token(box):
    _, token = auth.register("chen", "c4e-pass-1")
    auth.logout(token)
    assert auth.user_of(token) is None
    assert auth.user_of("forged-token") is None  # 伪造令牌不抛异常，直接 None
    assert auth.user_of(None) is None

    # 把过期时间调到过去，user_of 应该顺手清掉这行
    _, token2 = auth.login("chen", "c4e-pass-1")
    import sqlite3

    conn = sqlite3.connect(settings.sqlite_path)
    conn.execute("UPDATE auth_tokens SET expires_at=1 WHERE 1=1")
    conn.commit()
    conn.close()
    assert auth.user_of(token2) is None


def test_update_profile_and_password(box):
    user, _ = auth.register("chen", "c4e-pass-1")
    auth.update(user["id"], display="陈工", avatar="🦊")
    assert auth._profile(user["id"])["display"] == "陈工"

    # 改密码必须验原密码，改完旧密码失效
    with pytest.raises(auth.AuthError, match="原密码"):
        auth.update(user["id"], pwd="new-pass-1", old_pwd="nope")
    auth.update(user["id"], pwd="new-pass-1", old_pwd="c4e-pass-1")
    with pytest.raises(auth.AuthError):
        auth.login("chen", "c4e-pass-1")
    assert auth.login("chen", "new-pass-1")[0]["id"] == user["id"]


def test_list_users_never_leaks_credentials(box):
    auth.register("chen", "c4e-pass-1")
    rows = auth.list_users()
    assert [r["name"] for r in rows] == ["chen"]
    assert all(set(r) == {"id", "name", "display", "avatar", "createdAt", "lastLogin"}
               for r in rows)


# ---------------- 工具开关 ----------------

def test_toggle_filters_tool_table(box):
    class T:
        def __init__(self, name):
            self.name = name

    pool = [T("files_read"), T("web_fetch"), T("terminal")]
    assert [t.name for t in custom_tools.filter_tools(pool)] == [
        "files_read", "web_fetch", "terminal"]

    custom_tools.set_disabled(["web_fetch"])
    assert [t.name for t in custom_tools.filter_tools(pool)] == ["files_read", "terminal"]
    # 关掉只是"不给模型看"，实现对象还在（设置可回滚，不做破坏性删除）
    assert len(pool) == 3

    custom_tools.set_disabled([])
    assert len(custom_tools.filter_tools(pool)) == 3


def test_disabled_tolerates_dirty_value(box):
    settings_store.update({"tools.disabled": "不是 JSON"})
    assert custom_tools.disabled() == set()
    assert len(custom_tools.filter_tools([type("T", (), {"name": "x"})()])) == 1


# ---------------- 自定义工具 ----------------

def test_custom_tool_save_and_build(box):
    saved = custom_tools.save({
        "name": "Say-Hi",
        "description": "跟某人打招呼",
        "command": "echo hi {{who}}",
        "args": [{"name": "who", "description": "名字", "required": True}],
        "timeout": 5,
    })
    assert saved["name"] == "say-hi"
    assert Path(saved["path"]).exists()

    built = custom_tools.build_custom_tools()
    assert [t.name for t in built] == ["custom__say-hi"]
    out = built[0].invoke({"who": "chen"})
    assert "hi chen" in out

    # 描述给模型看，工具清单里也要带上
    desc = custom_tools.describe_custom()[0]
    assert desc["name"] == "custom__say-hi" and desc["risk"] == "2"
    # 自定义工具一律按能执行任意命令算：审批不能省
    assert custom_tools.risk_of("custom__say-hi") == 2
    assert custom_tools.risk_of("files_read") == 1


def test_custom_tool_validation(box):
    with pytest.raises(custom_tools.ToolError, match="工具名"):
        custom_tools.save({"name": "9bad", "description": "x", "command": "echo"})
    with pytest.raises(custom_tools.ToolError, match="描述"):
        custom_tools.save({"name": "ok-name", "description": "", "command": "echo"})
    with pytest.raises(custom_tools.ToolError, match="命令"):
        custom_tools.save({"name": "ok-name", "description": "x", "command": ""})
    # 模板引用了没声明的参数：保存时就拦住，不留到运行时炸
    with pytest.raises(custom_tools.ToolError, match="参数列表"):
        custom_tools.save({
            "name": "ok-name", "description": "x",
            "command": "echo {{who}}", "args": [],
        })


def test_custom_tool_delete_also_cleans_disabled(box):
    custom_tools.save({"name": "say-hi", "description": "x", "command": "echo hi"})
    custom_tools.set_disabled(["custom__say-hi"])
    assert custom_tools.delete("say-hi") is True
    assert custom_tools.list_custom() == []
    assert custom_tools.disabled() == set()   # 不残留指向已删工具的规则
    assert custom_tools.delete("say-hi") is False


def test_custom_tool_revision_changes(box):
    custom_tools.save({"name": "a-one", "description": "x", "command": "echo 1"})
    rev1 = custom_tools.revision()
    custom_tools.save({"name": "b-two", "description": "x", "command": "echo 2"})
    # 工具表变了，主内核必须能感知到并重建
    assert custom_tools.revision() != rev1


# ---------------- 技能增删 ----------------

def test_skill_save_read_delete(box):
    saved = skills.save_skill("代码审查", "审 PR 用", "1. 只看 diff\n2. 指出风险\n", scope="global")
    assert Path(saved["path"]).exists()
    text = Path(saved["path"]).read_text(encoding="utf-8")
    assert text.startswith("---\nname: 代码审查") and "审 PR 用" in text

    names = [s["name"] for s in skills.list_skills()]
    assert "代码审查" in names

    assert skills.delete_skill("代码审查", scope="global") is True
    assert skills.delete_skill("代码审查", scope="global") is False


def test_skill_rename_moves_directory(box):
    skills.save_skill("old-name", "旧", "内容", scope="global")
    skills.save_skill("new-name", "新", "内容", scope="global", previous="old-name")
    root = Path(settings.sqlite_path).parent / "skills"
    assert (root / "new-name" / "SKILL.md").exists()
    assert not (root / "old-name").exists()   # 改名不是留两份


def test_skill_rejects_empty_name(box):
    with pytest.raises(ValueError, match="不能为空"):
        skills.save_skill("   ", "x", "y", scope="global")


# ---------------- 工作流 ----------------

def test_workflow_save_read_delete(box):
    saved = workflows.save({
        "name": "Review-Flow",
        "description": "先读需求再改",
        "steps": [
            {"name": "读需求", "prompt": "读 {{input}}", "agent": "explore"},
            {"name": "改代码", "prompt": "基于 {{prev}} 改"},
        ],
    })
    assert saved["name"] == "review-flow"
    assert [s["name"] for s in saved["steps"]] == ["读需求", "改代码"]
    # 没写 agent 的步骤落默认值，运行时不会拿到空字符串
    assert saved["steps"][1]["agent"] == "general-purpose"

    assert [w["name"] for w in workflows.list_workflows()] == ["review-flow"]
    assert workflows.delete("review-flow") is True
    assert workflows.list_workflows() == []


def test_workflow_validation(box):
    with pytest.raises(workflows.WorkflowError, match="工作流名"):
        workflows.validate({"name": "Bad Name", "steps": [{"prompt": "x"}]})
    with pytest.raises(workflows.WorkflowError, match="至少"):
        workflows.validate({"name": "ok-flow", "steps": []})
    with pytest.raises(workflows.WorkflowError, match="第 1 步"):
        workflows.validate({"name": "ok-flow", "steps": [{"name": "空步"}]})
    with pytest.raises(workflows.WorkflowError, match="没有名为"):
        workflows.run("no-such-flow", "x")


def test_workflow_run_substitutes_placeholders(box, monkeypatch):
    """不连真实模型：把 build_subagent 换成假代理，只验证输入串联。"""
    workflows.save({
        "name": "smoke",
        "steps": [
            {"name": "一", "prompt": "输入是 {{input}}"},
            {"name": "二", "prompt": "上一步是 {{prev}}"},
        ],
    })

    seen: list[str] = []

    class FakeMsg:
        type = "ai"

        def __init__(self, content):
            self.content = content

    class FakeAgent:
        def invoke(self, payload, config=None):
            text = payload["messages"][0].content
            seen.append(text)
            return {"messages": [FakeMsg(f"回复({text})")]}

    import app.agent as agent_mod

    monkeypatch.setattr(agent_mod, "build_subagent", lambda cfg, spec: FakeAgent())
    out = workflows.run("smoke", "我的原始输入")

    assert out["name"] == "smoke" and len(out["steps"]) == 2
    assert seen[0] == "输入是 我的原始输入"
    assert seen[1] == "上一步是 回复(输入是 我的原始输入)"
    assert all(s["ok"] for s in out["steps"])


def test_workflow_step_failure_keeps_previous_results(box, monkeypatch):
    workflows.save({
        "name": "half",
        "steps": [{"name": "一", "prompt": "ok"}, {"name": "二", "prompt": "boom"}],
    })
    calls = {"n": 0}

    class FakeAgent:
        def invoke(self, payload, config=None):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("模型挂了")
            return {"messages": [type("M", (), {"type": "ai", "content": "第一步好了"})()]}

    import app.agent as agent_mod

    monkeypatch.setattr(agent_mod, "build_subagent", lambda cfg, spec: FakeAgent())
    out = workflows.run("half", "x")

    assert out["steps"][0]["ok"] is True
    assert out["steps"][1]["ok"] is False and "模型挂了" in out["steps"][1]["output"]
    assert len(out["steps"]) == 2   # 失败即停，但不吞掉已经跑出来的结果


# ---------------- Loop 参数 ----------------

def test_max_steps_clamped(box):
    settings_store.update({"agent.maxSteps": 24})
    assert settings_store.values()["agent.maxSteps"] == 24
    settings_store.update({"agent.maxSteps": 99999})   # 脏值不能把递归上限顶穿
    assert settings_store.values()["agent.maxSteps"] == 500
