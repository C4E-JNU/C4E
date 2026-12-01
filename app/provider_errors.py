"""provider 侧两类"可恢复故障"的识别：上下文溢出、输出被截断。

为什么单独成模块而不是散在 api/main.py 里：

1) **溢出要能救场**。撞模型窗口时各家的报错文案完全不同（OpenAI 说
   `context_length_exceeded`，DeepSeek 说 `maximum context length`，Anthropic 说
   `prompt is too long`，本地 vLLM/Ollama 又各有各的说法）。识别错了就两难：
   误判成溢出 → 白压一次上下文还可能把用户的会话改坏；漏判 → 直接把这个字面
   报错丢给用户，他也不知道该怎么处理。所以这些 marker 集中一处维护。

2) **截断和溢出是两件事**。截断（`finish_reason == "length"`）不是错误，请求是
   成功返回的，只是模型写到一半被 `max_tokens` 掐了；溢出是请求失败。主流
   （ZCode 的 `output-token-continuation` / `reactive-compact`）也是分开两条路。

对照来源：dsh `packages/compaction` 的 `context-overflow` 触发条件、
ZCode `apps/zcode-cli` 的 `reactive-compact` 与 `output-token-continuation`。
"""
from __future__ import annotations

from typing import Any

# 各家的溢出报错特征串（小写比较）。宁窄勿宽：像 "token" 这种泛词绝不能放进来，
# 否则"tokens 不足/额度用尽"会被误判成溢出，白压一次上下文。
_OVERFLOW_MARKERS = (
    "context_length_exceeded",
    "maximum context length",
    "context length exceeded",
    "context window",
    "prompt is too long",
    "input is too long",
    "too many tokens",
    "reduce the length of the messages",
    "maximum number of tokens",
    "request too large",
    "string too long",
    "exceeds the maximum",
)

# finish_reason 里表示"被输出上限截断"的值。DeepSeek/OpenAI 用 "length"，
# Anthropic 用 "max_tokens"，部分兼容网关直接回 "length" 或数字。
_TRUNCATED_REASONS = ("length", "max_tokens", "max_output_tokens", "model_length")


def is_context_overflow(exc: BaseException) -> bool:
    """错误是不是"上下文超了模型窗口"。

    只看异常文本：各家 SDK 的异常类型不统一（openai.BadRequestError /
    APIStatusError / 自定义），按类型判断会漏掉一半供应商。
    """
    text = str(exc).lower()
    return any(m in text for m in _OVERFLOW_MARKERS)


def finish_reason(message: Any) -> str:
    """从 AIMessage 里取 finish_reason，兼容各家不同的字段位置。"""
    meta = getattr(message, "response_metadata", None) or {}
    if not isinstance(meta, dict):
        meta = {}
    for key in ("finish_reason", "stop_reason", "finishReason"):
        val = meta.get(key)
        if val:
            return str(val).lower()
    # DeepSeek 有时把它塞在 additional_kwargs 里
    extra = getattr(message, "additional_kwargs", None) or {}
    if isinstance(extra, dict):
        for key in ("finish_reason", "stop_reason"):
            val = extra.get(key)
            if val:
                return str(val).lower()
    return ""


def is_truncated(message: Any) -> bool:
    """这条 AIMessage 是否被输出上限截断（不是错误，是"话说一半"）。

    有 tool_calls 的一律不算：参数 JSON 被截断时再让模型"接着说"，它会开始
    复述半个 JSON，反而把状态搞乱——这种应该报错让用户提高上限，而不是续写。
    """
    if getattr(message, "tool_calls", None):
        return False
    return finish_reason(message) in _TRUNCATED_REASONS


def is_truncation_reason(reason: str) -> bool:
    """finish_reason 字符串本身是不是截断（流式消费侧拿到的是裸字符串）。"""
    return (reason or "").lower() in _TRUNCATED_REASONS
