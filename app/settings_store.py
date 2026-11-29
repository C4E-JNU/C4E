"""运行时参数中心：一份 schema，前后端共用。

为什么要有这个模块
------------------
之前"参数"散在三处：config.py 的环境变量、SettingsPage 里的 localStorage、
agent.py 里的魔数（0.8 / 20）。用户在界面上改一项，内核根本不知道——那是假开关。
这里把**真正会影响运行行为**的参数收成一张表：

- `DEFAULTS`：唯一默认值来源，环境变量只作为初始值（见 _defaults()）。
- `SCHEMA`：给前端渲染用的元数据（label/desc/类型/范围/单位）。
  前端不再硬编码滑块，后端加一个参数，设置页自动多一行。
- `values()`：从 SQLite 的 settings 表读覆盖值，逐项做类型转换与范围钳制。
  脏数据（手改库、旧版本残留）不会让内核炸掉，只会退回默认值。

为什么不缓存：一次读 20 行的 KV 表，SQLite 内存页命中是微秒级；
缓存反而会在「改完设置 → 下一轮没生效」这种地方制造 bug。
"""
from __future__ import annotations

import json
from typing import Any

from . import db
from .config import settings

# ---------------- 默认值 ----------------

DEFAULTS: dict[str, Any] = {
    # 记忆三层：是否注入系统提示
    "mem.global": True,
    "mem.group": True,
    "mem.session": True,
    # 每轮结束后自动往组内记忆追加一条任务摘要
    "mem.autoGroup": True,
    # 单层记忆注入上限（字符），超出保留最近的尾部
    "mem.maxChars": 6000,

    # 上下文窗口与压缩
    "ctx.budget": 64000,
    "ctx.strategy": "summary",  # summary | clear | off
    "ctx.compactAt": 0.8,       # 占用预算的比例，达到即触发
    "ctx.keepMessages": 20,     # 摘要压缩后保留的最近消息条数
    "ctx.keepToolResults": 3,   # 清理旧工具结果时保留的最近条数
    "ctx.trimToSummarize": 4000,  # 送进摘要器的原文上限（tokens）
    "ctx.summaryPrompt": "",    # 留空 = 用框架默认提示词

    # 大结果落盘
    "ctx.spill": True,
    "ctx.spillTokens": 900,
    "ctx.spillHead": 24,
    "ctx.spillTail": 8,

    # 模型
    "model.name": settings.model.split(":", 1)[-1],
    "model.temperature": 0.0,
    "model.maxTokens": 0,  # 0 = 供应商默认
    "model.topP": 1.0,

    # 追加到系统提示的自定义指令（个性化）
    "prompt.append": "",
}

# ---------------- 参数元数据（前端据此渲染） ----------------

SCHEMA: list[dict[str, Any]] = [
    # 记忆
    {
        "key": "mem.global", "group": "memory", "kind": "bool",
        "label": "注入全局记忆",
        "desc": "全局记忆对所有分组、所有对话生效，适合放长期偏好与硬性规则。",
    },
    {
        "key": "mem.group", "group": "memory", "kind": "bool",
        "label": "注入组内记忆",
        "desc": "组内记忆只在该分组的对话里出现，记录这个项目的目标、结论和踩过的坑。",
    },
    {
        "key": "mem.session", "group": "memory", "kind": "bool",
        "label": "注入本次对话记忆",
        "desc": "只属于当前会话的备注，切换任务不会带过去。",
    },
    {
        "key": "mem.autoGroup", "group": "memory", "kind": "bool",
        "label": "自动记录组内进度",
        "desc": "每轮结束追加一行「时间 · 诉求 → 产出」。不额外调用模型，不花 token。",
    },
    {
        "key": "mem.maxChars", "group": "memory", "kind": "int",
        "label": "单层注入上限", "min": 500, "max": 20000, "step": 500, "unit": "字符",
        "desc": "超过后只保留最近的尾部，避免记忆本身把上下文吃满。",
    },
    # 上下文
    {
        "key": "ctx.budget", "group": "context", "kind": "int",
        "label": "上下文窗口预算", "min": 8000, "max": 256000, "step": 1000, "unit": "tokens",
        "desc": "计量与压缩都以它为基准。设成模型真实窗口（DeepSeek 128K）即可。",
    },
    {
        "key": "ctx.strategy", "group": "context", "kind": "enum",
        "label": "压缩方式",
        "desc": "三种都由框架提供，不是自写逻辑。",
        "options": [
            ["summary", "摘要压缩"],
            ["clear", "清理旧工具结果"],
            ["off", "不做压缩"],
        ],
    },
    {
        "key": "ctx.compactAt", "group": "context", "kind": "float",
        "label": "触发压缩的占用比", "min": 0.5, "max": 0.95, "step": 0.05,
        "desc": "达到「预算 × 该比例」就触发。提前太多会频繁压缩，太晚容易撞墙。",
    },
    {
        "key": "ctx.keepMessages", "group": "context", "kind": "int",
        "label": "压缩后保留最近消息", "min": 4, "max": 100, "step": 2, "unit": "条",
        "desc": "只对「摘要压缩」有效。按条数保留比按比例更可预测。",
    },
    {
        "key": "ctx.keepToolResults", "group": "context", "kind": "int",
        "label": "保留最近工具结果", "min": 1, "max": 20, "step": 1, "unit": "条",
        "desc": "只对「清理旧工具结果」有效：旧结果替换成占位符，对话文本不动。",
    },
    {
        "key": "ctx.trimToSummarize", "group": "context", "kind": "int",
        "label": "送摘要的原文上限", "min": 1000, "max": 32000, "step": 1000, "unit": "tokens",
        "desc": "摘要这一步本身也要花 token，这是它的输入上限。",
    },
    {
        "key": "ctx.summaryPrompt", "group": "context", "kind": "text",
        "label": "自定义摘要提示词", "advanced": True,
        "desc": "留空用框架默认（要求输出 SESSION INTENT / SUMMARY / ARTIFACTS / NEXT STEPS）。必须包含 {messages}。",
    },
    {
        "key": "ctx.spill", "group": "context", "kind": "bool",
        "label": "大结果落盘",
        "desc": "工具结果过大时写进分组目录的 .spill/，只把首尾和路径给模型；模型需要细节时自己去读。",
    },
    {
        "key": "ctx.spillTokens", "group": "context", "kind": "int",
        "label": "落盘阈值", "min": 200, "max": 8000, "step": 100, "unit": "tokens",
    },
    {
        "key": "ctx.spillHead", "group": "context", "kind": "int",
        "label": "回传首部行数", "min": 4, "max": 200, "step": 4, "unit": "行",
    },
    {
        "key": "ctx.spillTail", "group": "context", "kind": "int",
        "label": "回传尾部行数", "min": 0, "max": 100, "step": 2, "unit": "行",
    },
    # 模型
    {
        "key": "model.name", "group": "model", "kind": "enum",
        "label": "对话模型",
        "options": [["deepseek-chat", "deepseek-chat"], ["deepseek-reasoner", "deepseek-reasoner"]],
        "desc": "改完下一轮生效；正在生成的这一轮不受影响。",
    },
    {
        "key": "model.temperature", "group": "model", "kind": "float",
        "label": "温度", "min": 0, "max": 2, "step": 0.1,
        "desc": "0 最稳定。写代码/跑工具建议 0；头脑风暴可调高。",
    },
    {
        "key": "model.maxTokens", "group": "model", "kind": "int",
        "label": "单次输出上限", "min": 0, "max": 16384, "step": 256, "unit": "tokens",
        "desc": "0 表示用供应商默认。",
    },
    {
        "key": "model.topP", "group": "model", "kind": "float",
        "label": "top_p", "min": 0.01, "max": 1, "step": 0.01,
        "desc": "与温度配合采样；一般不用改。",
    },
    # 个性化
    {
        "key": "prompt.append", "group": "prompt", "kind": "text",
        "label": "追加系统指令",
        "desc": "拼在基础系统提示之后、记忆之前。写角色、语气、输出格式这类长期约束。",
    },
]

_BY_KEY = {i["key"]: i for i in SCHEMA}


def _coerce(item: dict[str, Any], value: Any) -> Any:
    """把库里的值转成参数声明的类型；越界钳制，坏值退回默认。"""
    kind = item["kind"]
    default = DEFAULTS[item["key"]]
    try:
        if kind == "bool":
            if isinstance(value, str):
                return value.strip().lower() not in ("", "0", "false", "no", "off")
            return bool(value)
        if kind == "int":
            number = int(float(value))
        elif kind == "float":
            number = float(value)
        elif kind == "enum":
            allowed = {o[0] for o in item.get("options", [])}
            return value if value in allowed else default
        else:  # text
            return str(value)
    except (TypeError, ValueError):
        return default
    if "min" in item:
        number = max(item["min"], number)
    if "max" in item:
        number = min(item["max"], number)
    return round(number, 3) if kind == "float" else number


def values() -> dict[str, Any]:
    """当前生效值 = 默认值 + 库里的覆盖值（逐项校验）。"""
    raw = db.load_settings()
    out: dict[str, Any] = {}
    for item in SCHEMA:
        out[item["key"]] = _coerce(item, raw.get(item["key"], DEFAULTS[item["key"]]))
    # 旧版前端把「启用记忆」存成 memory: true，迁移到 mem.global
    if "memory" in raw and "mem.global" not in raw:
        out["mem.global"] = _coerce(_BY_KEY["mem.global"], raw["memory"])
    return out


def get(key: str) -> Any:
    return values().get(key, DEFAULTS.get(key))


def update(patch: dict[str, Any]) -> dict[str, Any]:
    """只接受 schema 里的键：前端多传的主题/字号照旧存，但不进内核。"""
    known = {k: v for k, v in patch.items() if k in DEFAULTS}
    if known:
        db.save_settings(known)
    return values()


def fingerprint() -> str:
    """参数指纹：变了才重建 agent（模型与中间件在构建期固定）。"""
    return json.dumps(values(), sort_keys=True, ensure_ascii=False)


def describe() -> dict[str, Any]:
    return {"schema": SCHEMA, "values": values()}
