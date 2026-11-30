"""编辑 / 重新生成的历史截断链路。

主流协议（ai@7 源码核实）：sendMessage({text, messageId}) / regenerate({messageId})
客户端丢弃 messageId 之后的消息；服务端参考实现（vercel/ai-chatbot）按 messageId
截断持久化历史。我们的对应实现：
    events.find_turn_anchor → events.truncate_from → agent.rebuild_thread_from_events
原则：事件日志是唯一真相，截断日志后内核状态从日志重新投影。
"""

import pytest


def _setup(monkeypatch, tmp_path):
    from app import db
    from app.config import settings

    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "trunc.sqlite"))
    db.init_db()
    return db


def _seed_two_turns(sid) -> dict:
    """两轮对话：第一轮带一次工具调用，第二轮纯文本。返回关键 id。"""
    from api.recorder import TurnRecorder
    from app import events

    t1 = events.begin_turn(sid, "第一问")
    r1 = TurnRecorder(sid, t1["turnId"])
    r1.feed(
        'data: {"type":"tool-input-available","toolCallId":"c1",'
        '"toolName":"calculator","input":{"expression":"1+1"}}\n\n'
    )
    r1.feed('data: {"type":"tool-output-available","toolCallId":"c1","output":2}\n\n')
    r1.feed('data: {"type":"text-delta","id":"a","delta":"第一答"}\n\n')
    r1.commit()
    t2 = events.begin_turn(sid, "第二问")
    r2 = TurnRecorder(sid, t2["turnId"])
    r2.feed('data: {"type":"text-delta","id":"b","delta":"第二答"}\n\n')
    r2.commit()
    return {"t1": t1, "t2": t2}


def test_find_turn_anchor_by_user_and_assistant_id(monkeypatch, tmp_path):
    """u_* 直接命中 TURN_START；a_* 要回退到该轮的 TURN_START。"""
    from app import events

    db = _setup(monkeypatch, tmp_path)
    sid = db.create_session(title="[test] 截断锚点")["id"]
    ids = _seed_two_turns(sid)

    # 用户消息 id：命中自己那轮的 TURN_START
    a2 = events.find_turn_anchor(sid, ids["t2"]["messageId"])
    assert a2 is not None
    assert a2["text"] == "第二问"
    assert a2["messageId"] == ids["t2"]["messageId"]

    # 助手消息 id（派生消息里的 a_*）：回退到第一轮 TURN_START
    msgs = events.derive_messages(sid)
    assistant_id = msgs[1]["id"]
    a1 = events.find_turn_anchor(sid, assistant_id)
    assert a1 is not None
    assert a1["text"] == "第一问"
    assert a1["seq"] < a2["seq"]

    # 不存在的 id：返回 None，绝不能误删
    assert events.find_turn_anchor(sid, "不存在的 id") is None


def test_truncate_from_keeps_prior_turns(monkeypatch, tmp_path):
    """从第二轮起删：日志只剩第一轮，派生消息与续传锚点同步收缩。"""
    from app import events

    db = _setup(monkeypatch, tmp_path)
    sid = db.create_session(title="[test] 截断日志")["id"]
    ids = _seed_two_turns(sid)
    last_seq_before = events.last_seq(sid)

    a2 = events.find_turn_anchor(sid, ids["t2"]["messageId"])
    removed = events.truncate_from(sid, a2["seq"])
    assert removed > 0
    assert events.last_seq(sid) < last_seq_before

    msgs = events.derive_messages(sid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["parts"][0]["text"] == "第一问"


def test_rebuild_thread_from_events(monkeypatch, tmp_path):
    """投影重建：文本 → Human/AIMessage，工具 part → 配对的 AIMessage(tool_calls)+ToolMessage。

    agent 用桩替身截获 update_state，只验证投影结果与顺序；
    与 LangGraph 的真实联动由带真实模型的端到端验证覆盖。
    """
    from app import agent as agent_mod

    db = _setup(monkeypatch, tmp_path)
    sid = db.create_session(title="[test] 内核重建")["id"]
    _seed_two_turns(sid)

    updates: list = []

    class StubAgent:
        def update_state(self, config, values):
            updates.append((config, values["messages"]))

    monkeypatch.setattr(agent_mod, "get_agent", lambda: StubAgent())
    agent_mod.rebuild_thread_from_events(sid)

    assert len(updates) == 1
    config, msgs = updates[0]
    assert config["configurable"]["thread_id"] == sid

    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    kinds = [type(m).__name__ for m in msgs]
    # 第一轮：用户 → 工具组(AI+Tool) → 正文；第二轮：用户 → 正文
    assert kinds == [
        "HumanMessage", "AIMessage", "ToolMessage", "AIMessage",
        "HumanMessage", "AIMessage",
    ]
    assert msgs[0].content == "第一问"
    assert msgs[1].tool_calls[0]["name"] == "calculator"
    assert msgs[1].tool_calls[0]["args"] == {"expression": "1+1"}
    assert msgs[2].tool_call_id == msgs[1].tool_calls[0]["id"]
    assert msgs[3].content == "第一答"
    assert msgs[4].content == "第二问"


def test_last_turn_anchor_survives_repeated_regen(monkeypatch, tmp_path):
    """连续两次重新生成：begin_turn 沿用原消息 id，锚点不会丢。"""
    from api.recorder import TurnRecorder
    from app import events

    db = _setup(monkeypatch, tmp_path)
    sid = db.create_session(title="[test] 连续重生成")["id"]
    ids = _seed_two_turns(sid)
    user_mid = ids["t2"]["messageId"]

    # 第一次重新生成（模拟服务端：截断 + 用原 id 重开一轮 + 记录新回复）
    a = events.find_turn_anchor(sid, "不存在的 id")
    assert a is None
    a = events.find_turn_anchor(sid, user_mid)
    events.truncate_from(sid, a["seq"])
    again = events.begin_turn(sid, a["text"], message_id=a["messageId"])
    assert again["messageId"] == user_mid
    r = TurnRecorder(sid, again["turnId"])
    r.feed('data: {"type":"text-delta","id":"c","delta":"第二答（重生成）"}\n\n')
    r.commit()

    # 第二次重新生成：新助手消息的 a_* id 仍能锚回同一条用户消息
    msgs = events.derive_messages(sid)
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    a2 = events.find_turn_anchor(sid, msgs[3]["id"])
    assert a2 is not None and a2["messageId"] == user_mid
