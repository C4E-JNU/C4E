"""离线 Mock 模型：支持 bind_tools 的最小 ChatModel。

为什么不用官方 FakeMessagesListChatModel：它不实现 bind_tools，
而 create_agent 必然调用 bind_tools，会抛 NotImplementedError。
这里继承 SimpleChatModel 自己实现 _call 和 bind_tools，保证离线也能
演示完整的"模型 → 工具调用 → 结果回灌 → 最终答案"链路。
"""
from __future__ import annotations

from typing import Any, Iterator, Sequence

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import SimpleChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk


class ToolCallingMock(SimpleChatModel):
    """按固定脚本回放：第一次返回工具调用，之后返回文本答案。"""

    script: list[Any] = []
    _index: int = 0

    @property
    def _llm_type(self) -> str:
        return "tool-calling-mock"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any):
        # 工具 schema 已由 @tool 生成；mock 不需要真的传给模型，返回自身即可。
        return self

    def _call(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> str:
        # 判断当前处于第几步：看历史里有没有 ToolMessage
        has_tool_result = any(isinstance(m, ToolMessage) for m in messages)
        if not has_tool_result and self.script:
            return ""  # 由 _generate 发出工具调用
        for m in reversed(messages):
            if isinstance(m, AIMessage) and m.content:
                return m.content
        return "（mock 回答）"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        from langchain_core.outputs import ChatGeneration, ChatResult

        has_tool_result = any(isinstance(m, ToolMessage) for m in messages)
        if has_tool_result:
            msg = AIMessage(content="123 乘以 456 等于 56088。这是通过 calculator 工具计算得到的真实结果。")
        else:
            msg = AIMessage(
                content="",
                tool_calls=[{"name": "calculator", "args": {"expression": "123*456"}, "id": "mock_call_1"}],
            )
        return ChatResult(generations=[ChatGeneration(message=msg)])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs) -> Iterator[ChatGenerationChunk]:
        """逐字符吐出最终答案，模拟真实流式打字机。"""
        from langchain_core.messages import ToolCallChunk

        has_tool_result = any(isinstance(m, ToolMessage) for m in messages)
        if not has_tool_result:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[{"name": "calculator", "args": '{"expression": "123*456"}', "id": "mock_call_1", "index": 0}],
                )
            )
            return
        answer = "123 乘以 456 等于 56088。这是通过 calculator 工具计算得到的真实结果。"
        for i in range(0, len(answer), 4):
            piece = answer[i : i + 4]
            yield ChatGenerationChunk(message=AIMessageChunk(content=piece))
