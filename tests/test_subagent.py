"""子智能体单元测试：不依赖真实模型的纯逻辑部分。

跑子代理全流程需要 API key，属于端到端验证；这里测的是：
- 开关联动（关闭后工具表里不该出现 task）
- 两种子代理的工具集边界（explore 必须是只读、绝不能含 task）
- 帧渲染（data-subagent 快照的字段完整性）
"""
from app import subagent


def test_subagent_types_boundary():
    ro = {t.name for t in subagent._sub_tools("explore")}
    assert "files_write" not in ro and "shell_run" not in ro and "files_edit" not in ro
    assert "files_read" in ro and "search_grep" in ro
    # 防递归：无论哪种子代理都拿不到 task
    assert "task" not in ro
    full = {t.name for t in subagent._sub_tools("general-purpose")}
    assert "task" not in full
    assert "files_write" in full and "shell_run" in full


def test_task_tool_disabled_hides_from_registry():
    """设置里关掉 agent.subagents 后，工具注册表不再包含 task。"""
    from app import settings_store
    decl = subagent.describe_task_tool()
    assert decl is None or decl["name"] == "task"
    settings_store.update({"agent.subagents": False})
    try:
        assert subagent.describe_task_tool() is None
        assert subagent.is_enabled() is False
    finally:
        settings_store.update({"agent.subagents": True})
    assert subagent.is_enabled() is True


def test_emit_without_emitter_is_noop():
    """没有注册出口（调度器/测试环境）时，快照只该安静丢弃，不能抛异常。"""
    # 默认 ContextVar 为 None：直接调用不应抛
    subagent._emit({"type": "data-subagent", "id": "x", "data": {"status": "running"}})


def test_brief_args_truncates():
    brief = subagent._brief_args({"path": "a" * 200, "n": 3})
    assert len(brief) < 200 and "path=" in brief and "n=3" in brief
    assert subagent._parse_args("") == {}
    assert subagent._parse_args("not json") == {}
