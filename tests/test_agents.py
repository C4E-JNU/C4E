"""自定义子智能体：文件是唯一真相，这里测"写得进去、读得回来、按作用域覆盖"。

不测真实模型：派活链路（task 工具 → 子代理 stream）在 test_subagent 与端到端里覆盖。
"""
from pathlib import Path

import pytest

from app import agents_store, subagent
from app.config import settings


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    """独立数据目录：绝不能往真实的 data/agents 里写测试代理。"""
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    return tmp_path


def test_builtins_always_present(sandbox):
    names = [a["name"] for a in agents_store.list_agents()]
    assert names[:2] == ["general-purpose", "explore"]


def test_save_read_delete_roundtrip(sandbox):
    saved = agents_store.save_agent({
        "name": "reviewer",
        "description": "代码审查",
        "prompt": "只指出问题，不改文件。",
        "tools": ["files_read", "search_grep"],
        "model": "",
        "maxTurns": 30,
        "color": "purple",
        "scope": "user",
    })
    assert saved["tools"] == ["files_read", "search_grep"]
    # 落的是 markdown + frontmatter，不是数据库行：用户可以直接用编辑器改
    text = Path(saved["path"]).read_text(encoding="utf-8")
    assert text.startswith("---") and "name: reviewer" in text and "只指出问题" in text

    resolved = agents_store.resolve("reviewer")
    assert resolved["maxTurns"] == 30 and resolved["color"] == "purple"
    assert [t.name for t in subagent._sub_tools("reviewer")] == ["files_read", "search_grep"]

    assert agents_store.delete_agent("reviewer", "user") is True
    with pytest.raises(agents_store.AgentError):
        agents_store.resolve("reviewer")


def test_project_scope_overrides_user(sandbox):
    group = sandbox / "workspace" / "项目A"
    group.mkdir(parents=True)
    agents_store.save_agent({
        "name": "writer", "description": "用户级", "prompt": "A", "scope": "user",
    })
    agents_store.save_agent({
        "name": "writer", "description": "项目级", "prompt": "B", "scope": "project",
    }, str(group))
    assert agents_store.resolve("writer", str(group))["description"] == "项目级"
    # 别的分组只看到用户级
    assert agents_store.resolve("writer")["description"] == "用户级"


def test_tools_star_means_all_except_forbidden(sandbox):
    names = {t.name for t in subagent._sub_tools("general-purpose")}
    assert {"files_write", "shell_run", "files_read"} <= names
    # 防递归：子代理永远拿不到 task，也不碰计划模式
    assert not ({"task", "enter_plan_mode", "exit_plan_mode"} & names)


def test_invalid_payload_rejected(sandbox):
    with pytest.raises(agents_store.AgentError):
        agents_store.save_agent({"name": "有中文", "description": "x"})
    with pytest.raises(agents_store.AgentError):
        agents_store.save_agent({"name": "ok", "description": ""})
    # 内置不能删：它是内核的兜底
    with pytest.raises(agents_store.AgentError):
        agents_store.delete_agent("explore", "builtin")


def test_task_tool_description_lists_custom_agent(sandbox):
    agents_store.save_agent({
        "name": "data-cleaner", "description": "清洗 CSV", "scope": "user",
    })
    tool = subagent.make_task_tool()
    assert "data-cleaner" in (tool.description or "")
    assert "清洗 CSV" in (tool.description or "")
    # 名字必须还是 task：模型和工具注册表都按这个名字找
    assert tool.name == "task"
