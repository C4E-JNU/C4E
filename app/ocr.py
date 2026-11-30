"""OCR 降级：模型不接受图片时，把图片转成文字再送回模型。

⚠️ 这是**用户明确要求的特化，不是主流**（面试要讲清楚）
--------------------------------------------------------
源码核对结论：dsh / ZCode 都没有 OCR 兜底——
- dsh 只把图片换成确定性占位文本（`packages/llm/llm/src/content.ts:79-82`
  `[image omitted because this model accepts text only; attachment sha256:...]`）；
- ZCode 请求前就校验并抛错（`adapters/src/model/model.ts:168-173`），
  设计文档明确"能力投影发生在首次请求之前；不得依赖 invalid_model_request 失败后重试"
  （docs/compact-media-capability-projection.md:38-40）。
- 两家都是白名单默认纯文本（dsh config.ts:94 `.default(['text'])`、
  ZCode zcode-builtin.json:1277-1283 catch-all `supportsImage: false`）。

用户 2026-11-30 明确指示："大部分模型都是多模态，不需要特地工具或者代码去分析
模型是不是多模态，通常默认多模态，次选 OCR。" 因此本模块按特化实现：
1. 不猜模型名能力（我们删掉了 `_supports_image()` 的名字匹配）；
2. 默认把图片直发给模型；
3. 只有 provider 明确报"不支持图片"时，才 OCR 成文字重试这一轮。

为什么用 RapidOCR：纯 Python + ONNX，无需系统级 tesseract，中文识别可用；
延迟加载（只有真降级时才 import），不拖慢正常的多模态路径。
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

_ENGINE: Any = None
_LOCK = threading.Lock()


def _engine():
    global _ENGINE
    if _ENGINE is None:
        with _LOCK:
            if _ENGINE is None:
                from rapidocr_onnxruntime import RapidOCR
                _ENGINE = RapidOCR()
    return _ENGINE


def available() -> bool:
    """依赖没装时返回 False，让调用方退化成占位文本而不是整轮失败。"""
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def image_to_text(data: bytes) -> tuple[str, bool]:
    """识别图片中的文字。返回 (文本, 是否成功)。

    RapidOCR 接受 bytes / ndarray / 路径；我们传 bytes 避免临时文件。
    结果形如 [[box, text, score], ...] 或 (None, None)。
    """
    if not available():
        return "", False
    try:
        result, _ = _engine()(data)
        if not result:
            return "", True  # 识别成功但没有文字（纯图形）
        lines = [str(item[1]).strip() for item in result if len(item) >= 2 and str(item[1]).strip()]
        return "\n".join(lines), True
    except Exception:
        return "", False


def is_image_unsupported(exc: BaseException) -> bool:
    """判断 provider 的错误是不是"这个模型不接受图片"。

    特化路径（用户要求默认多模态 + 失败降级 OCR）：只对明确的"不支持图片"
    错误降级，网络错误/配额不足/内容审核拒绝都不能误判成能力问题——否则会
    白跑一遍 OCR 还可能把真正的错误藏掉。
    """
    text = str(exc).lower()
    markers = (
        "image_url", "image url", "does not support image", "doesn't support image",
        "multimodal", "vision", "invalid_image", "unsupported_content",
        "image input", "image is not supported", "not support images",
        "attachments are not supported", "unsupported media type",
    )
    return any(m in text for m in markers)


def build_fallback_text(name: str, text: str, ok: bool) -> str:
    """OCR 结果包装成模型可读的提示；OCR 不可用时退回主流占位文本语义。"""
    if ok and text:
        return (
            f"[图片 {name} 已通过 OCR 转为文字，原图因当前模型不支持图片未发送]\n"
            f"{text[:8000]}"
        )
    if ok:
        return f"[图片 {name} 已收到，OCR 未识别出文字（可能是纯图形）]"
    return (
        f"[image omitted because this model accepts text only; "
        f"attachment name:{name}]（OCR 引擎不可用）"
    )
