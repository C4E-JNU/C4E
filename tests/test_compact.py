"""上下文治理：手动压缩、分层裁剪、环境注入、AGENTS.md、占用明细。

为什么要单独一组测试（对照主流）
--------------------------------
这一整块是"长会话能不能用"的地基，而且全是**静默失败**型的坑：
- 压缩只改界面不改内核 → 用户以为省了，模型下一轮仍看得见全量；
- 裁剪只改请求不改状态 → 每一步白裁一遍，状态越滚越大；
- 占用条按全量显示 → 压完数字不降，用户以为没生效；
- 时间/目录不注入 → 模型自己猜日期、花两三步探路。

所以断言都落在"内核状态"与"接口返回值"上，而不是"函数被调用过"。
摘要那一步要真调模型，测试里替换掉（不打真实 API），其余全按真实链路走。
"""
from __future__ import annotations

import pytest

from app import compact, context as ctx_util, db, env_context, events, instructions
from app.agent import PruneToolResults, _prune_text
from app.config import settings as app_settings


@pytest.fixture()
def box(tmp_path, monkeypatch):
    """隔离的库与数据目录：不碰真实 data/，也不留测试会话。"""
    monkeypatch.setattr(app_settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(app_settings, "sqlite_path", str(tmp_path / "data" / "t.sqlite"))
    monkeypatch.setattr(app_settings, "workspace", str(tmp_path / "ws"))
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    db.init_db()
    group = db.ensure_default_group()
    sid = db.create_session("会话", str(box_dir(group)), group["id"])["id"]
    return {"tmp": tmp_path, "gid": group["id"], "sid": sid}


def box_dir(group):
    from pathlib import Path

    return Path(group["path"])


def _turn(sid: str, user: str, answer: str) -> str:
    turn = events.begin_turn(sid, user)
    events.append(sid, turn["turnId"], events.ASSISTANT_START, {"messageId": f"a_{turn['turnId']}"})
    events.append(sid, turn["turnId"], events.PART_TEXT, {"partId": "p1", "text": answer})
    events.end_turn(sid, turn["turnId"], "ok", 10)
    return turn["turnId"]


def _filler(i: int) -> str:
    """像真实对话那样有实质长度：太短的会话压完反而更占（摘要+前置语也要额度）。"""
    return f"回答{i}：" + "这一段是推理过程与结论的说明。" * 40


# ---------------- 手动压缩 ----------------

def test_compact_rewrites_boundary_and_keeps_log(box, monkeypatch):
    """压缩只改"模型看得见什么"，日志一条不删。"""
    sid = box["sid"]
    for i in range(8):
        _turn(sid, f"问题{i}" + "的详细描述" * 20, _filler(i))

    before = events.derive_messages(sid)
    assert len(before) == 16  # 8 问 + 8 答

    monkeypatch.setattr(compact, "_summarize", lambda text, cfg: "摘要：前七轮在讨论问题0-6")
    out = compact.summarize_now(sid, keep=4)

    assert out["ok"] is True
    assert out["items"] == 12            # 16 条里保留最近 4 条，压掉 12 条
    assert out["saved"] > 0
    # 日志仍是全量：derive_messages 不做压缩判断（界面要继续显示全部历史）
    assert len(events.derive_messages(sid)) == 16
    # 而模型侧看到的量变小了
    eff = compact.effective(sid)
    assert eff["compacted"] is True
    assert eff["count"] == 5             # 1 条摘要 + 保留的 4 条
    assert eff["rawCount"] == 16


def test_compact_writes_record_and_is_reentrant(box, monkeypatch):
    """第二次压缩在第一次的边界上继续，记录叠加而不是互相覆盖。"""
    sid = box["sid"]
    for i in range(10):
        _turn(sid, f"追问{i}" + "的补充说明" * 20, _filler(i))
    monkeypatch.setattr(compact, "_summarize", lambda text, cfg: "第一版摘要")
    first = compact.summarize_now(sid, keep=4)
    monkeypatch.setattr(compact, "_summarize", lambda text, cfg: "第二版摘要")
    second = compact.summarize_now(sid, keep=4)

    assert first["ok"] and second["ok"]
    hist = events.compactions(sid)
    assert len(hist) == 2
    assert compact.describe(sid)["count"] == 2
    # 最新边界生效：模型侧仍然只有摘要 + 保留段
    eff = compact.effective(sid)
    assert eff["count"] == 5
    assert events.compaction(sid)["summary"] == "第二版摘要"


def test_compact_refuses_when_nothing_to_do(box, monkeypatch):
    """历史太短时明确拒绝，而不是压出一份空摘要充数。"""
    sid = box["sid"]
    _turn(sid, "只有一个问题", "只有一个回答")
    monkeypatch.setattr(compact, "_summarize", lambda text, cfg: "不该被调用")
    out = compact.summarize_now(sid, keep=4)
    assert out["ok"] is False
    assert "没有可压缩" in out["detail"]
    assert events.compactions(sid) == []


def test_compact_refuses_when_it_would_not_save(box, monkeypatch):
    """压了不省就别压：短消息 + 长摘要 = 越压越大，这种"成功"是假的。"""
    sid = box["sid"]
    for i in range(6):
        _turn(sid, f"q{i}", f"a{i}")
    monkeypatch.setattr(compact, "_summarize", lambda text, cfg: "很长的摘要" * 200)
    out = compact.summarize_now(sid, keep=2)
    assert out["ok"] is False
    assert "不会更省" in out["detail"]
    assert events.compactions(sid) == []


# ---------------- 分层裁剪 ----------------

def test_prune_text_is_idempotent():
    """裁过的不再裁：否则反复压缩会把中间段压成一片空白。"""
    long = "头" * 2000 + "尾" * 1000
    once = _prune_text(long)
    assert "已裁剪" in once and len(once) < len(long)
    assert _prune_text(once) == once
    # 短内容原样返回
    assert _prune_text("短结果") == "短结果"


def test_prune_middleware_rewrites_state(box):
    """裁剪必须写回状态：只改请求的中间件等于每步白裁一遍。"""
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    big = "x" * 8000
    msgs = [
        HumanMessage(content="读一下这些文件"),
        AIMessage(content="", tool_calls=[
            {"name": "files_read", "args": {"path": "a"}, "id": "c1", "type": "tool_call"},
            {"name": "files_read", "args": {"path": "b"}, "id": "c2", "type": "tool_call"},
        ]),
        ToolMessage(content=big, tool_call_id="c1"),
        ToolMessage(content=big, tool_call_id="c2"),
    ]
    mw = PruneToolResults(trigger=10, keep=1)
    delta = mw.before_model({"messages": msgs}, None)
    assert delta is not None, "超过触发点必须产出新的状态"
    out = delta["messages"]
    # 第一条是 remove-all 标记，后面是整表重放
    assert type(out[0]).__name__ == "RemoveMessage"
    tools = [m for m in out[1:] if isinstance(m, ToolMessage)]
    assert len(tools) == 2
    # 最近 1 条不动，更早的那条被裁
    assert len(tools[1].content) == 8000
    assert "已裁剪" in tools[0].content
    # tool_call_id 必须保持配对，否则模型 API 会报孤立 tool_call
    assert tools[0].tool_call_id == "c1"


def test_prune_middleware_noop_below_trigger(box):
    from langchain_core.messages import HumanMessage

    mw = PruneToolResults(trigger=100000)
    assert mw.before_model({"messages": [HumanMessage(content="hi")]}, None) is None


# ---------------- 环境注入 ----------------

def test_env_block_has_clock_and_cwd(tmp_path):
    text = env_context.build(tmp_path, elapsed_min=95)
    assert "## 运行环境" in text
    assert "现在" in text and "星期" in text
    assert str(tmp_path) in text
    # 超过 60 分钟换算成小时，避免"距上一条 187 分钟"这种读起来费劲的表述
    assert "距上一条消息约 1 小时" in text


def test_env_block_reports_git(tmp_path):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    try:
        subprocess.run(["git", "init", "-q", str(repo)], check=True,
                       capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pytest.skip("环境里没有 git")
    text = env_context.build(repo)
    assert "git 分支" in text


def test_env_block_tolerates_non_repo(tmp_path):
    """没有 git 不是错误：环境块照样要能生成。"""
    text = env_context.build(tmp_path)
    assert "运行环境" in text
    assert "git 分支" not in text


# ---------------- AGENTS.md ----------------

def test_agents_md_chain_from_specific_to_broad(tmp_path, monkeypatch):
    monkeypatch.setattr(app_settings, "data_dir", str(tmp_path / "data"))
    root = tmp_path / "proj"
    deep = root / "src" / "pkg"
    deep.mkdir(parents=True)
    (root / "AGENTS.md").write_text("根约定：用 ruff", encoding="utf-8")
    (root / "src" / "AGENTS.md").write_text("src 约定：不要动 tests", encoding="utf-8")

    chain = instructions.project_chain(deep)
    # 具体 → 宽泛：预算不够时先丢宽泛的
    assert [p.parent.name for p in chain][0] == "src"
    body = instructions.prompt_section(deep)
    assert "根约定：用 ruff" in body and "src 约定" in body
    # 宽泛的排在前面，读起来像层级
    assert body.index("根约定") < body.index("src 约定")


def test_agents_md_budget_truncates_specific_file(tmp_path, monkeypatch):
    """最具体的那份超预算时要截断它，而不是整份丢掉。"""
    monkeypatch.setattr(app_settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(instructions, "CHAIN_BUDGET", 200)
    proj = tmp_path / "p2"
    proj.mkdir()
    (proj / "AGENTS.md").write_text("规则" * 500, encoding="utf-8")
    instructions.clear_cache()
    body = instructions.prompt_section(proj)
    assert "已截断" in body
    assert len(body) < 1200


def test_agents_md_absent_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(app_settings, "data_dir", str(tmp_path / "data"))
    instructions.clear_cache()
    assert instructions.prompt_section(tmp_path) == ""
    assert instructions.has_any(tmp_path) is False


# ---------------- 占用明细 ----------------

def test_breakdown_splits_categories(box):
    sid = box["sid"]
    _turn(sid, "问一句", "答一句")
    values = {"prompt.append": "", "ctx.budget": 64000}
    bd = ctx_util.breakdown(sid, box["gid"], values, mem_tokens=0)
    assert bd["system"] > 0
    assert bd["text"] > 0
    assert bd["tools"] == 0        # 这一轮没有工具调用
    assert "note" in bd


def test_breakdown_total_equals_sum_of_parts(box):
    """接口的 totalTokens 必须等于明细各项相加。

    曾经这两处各算一遍：占用条按会话消息算（28），明细却把系统提示和记忆
    也算进去（999），同一张卡片里两个数字对不上，看起来像 bug。
    """
    sid = box["sid"]
    _turn(sid, "问一句", "答一句")
    values = {"prompt.append": "", "ctx.budget": 64000}
    bd = ctx_util.breakdown(sid, box["gid"], values, mem_tokens=120)
    total = ctx_util.breakdown_total(bd)
    assert total == bd["system"] + bd["instructions"] + bd["memory"] + bd["text"] + bd["tools"]
    # 元信息不能被算进去
    assert total >= bd["memory"] + bd["system"] > 0
    assert ctx_util.breakdown_total({}) == 0


# ---------------- 兜底：撞窗口与输出截断 ----------------

def test_provider_error_classification():
    """溢出识别要紧：误判会把"额度用尽"当溢出白压一次上下文，漏判则把
    provider 的原始报错直接丢给用户。"""
    from app import provider_errors as pe

    class E(Exception):
        pass

    assert pe.is_context_overflow(E("Error code: 400 - maximum context length is 65536 tokens"))
    assert pe.is_context_overflow(E("context_length_exceeded"))
    assert pe.is_context_overflow(E("prompt is too long: 210000 tokens > 200000 maximum"))
    # 这三条都不是溢出，绝不能触发压缩重试
    assert not pe.is_context_overflow(E("insufficient quota: tokens exhausted"))
    assert not pe.is_context_overflow(E("invalid image_url format"))
    assert not pe.is_context_overflow(E("Connection reset by peer"))


def test_truncation_detection():
    from app import provider_errors as pe
    from langchain_core.messages import AIMessage

    assert pe.is_truncated(AIMessage(content="半截", response_metadata={"finish_reason": "length"}))
    assert pe.is_truncated(AIMessage(content="半截", response_metadata={"stop_reason": "max_tokens"}))
    assert not pe.is_truncated(AIMessage(content="完", response_metadata={"finish_reason": "stop"}))
    # 参数 JSON 被截断不续写：再"接着说"会让模型复述半个 JSON
    cut_tool = AIMessage(
        content="",
        tool_calls=[{"id": "c1", "name": "shell_run", "args": {}}],
        response_metadata={"finish_reason": "length"},
    )
    assert not pe.is_truncated(cut_tool)
    assert pe.finish_reason(AIMessage(content="", response_metadata={})) == ""


def test_continue_middleware_jumps_back_to_model():
    """截断后自动续写：跳回模型节点、只续有限次、正常结束不动。"""
    from app.agent import CONTINUE_MARK, ContinueOnTruncation
    from langchain_core.messages import AIMessage, HumanMessage

    def cut(text):
        return AIMessage(content=text, response_metadata={"finish_reason": "length"})

    mw = ContinueOnTruncation(max_continues=2)
    out = mw.after_model({"messages": [HumanMessage(content="数到 60"), cut("1 2 3")]}, None)
    assert out is not None and out["jump_to"] == "model"
    assert CONTINUE_MARK in out["messages"][0].content

    # 正常结束的回合不该被动到
    assert mw.after_model(
        {"messages": [AIMessage(content="完", response_metadata={"finish_reason": "stop"})]}, None
    ) is None

    # 已经续过 2 次还截断：停手（"还没写完"由 stream_events 记的 finish_reason 反映）
    msgs = [cut("a")] + [HumanMessage(content=CONTINUE_MARK) for _ in range(2)]
    msgs.append(cut("b"))
    assert mw.after_model({"messages": msgs}, None) is None

    # 0 = 关闭
    assert ContinueOnTruncation(max_continues=0).after_model(
        {"messages": [cut("半截")]}, None
    ) is None


def test_finish_reason_is_recorded_for_ui():
    """收尾原因必须能在消费侧读到：中间件跑在线程池、每次还可能换线程，
    节点内写的标记传不出来（实测 ContextVar 与 threading.local 都失效），
    所以由 stream_events 记录。"""
    from app import provider_errors as pe
    from app.agent import last_finish_reason, reset_finish_reason

    reset_finish_reason()
    assert last_finish_reason() == ""
    assert not pe.is_truncation_reason(last_finish_reason())
    assert pe.is_truncation_reason("length")
    assert pe.is_truncation_reason("max_tokens")
    assert not pe.is_truncation_reason("stop")
