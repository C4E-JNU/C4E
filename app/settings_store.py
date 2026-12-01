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

    # 工具开关（特化）：被关掉的工具不进模型工具表；存 JSON 数组字符串
    "tools.disabled": "[]",

    # 账户：默认不强制登录（本地工具，登录是为了身份与多用户隔离）
    "auth.required": False,

    # 上下文窗口与压缩
    "ctx.budget": 64000,
    "ctx.strategy": "summary",  # summary | clear | off
    "ctx.compactAt": 0.8,       # 占用预算的比例，达到即触发
    # 分层压缩的前置阶段（2026-12-01）：先裁旧工具结果，压力还在才摘要。
    # 比例比 compactAt 低，才能"先裁后摘"而不是同时发生。
    "ctx.prune": True,
    "ctx.pruneAt": 0.6,
    "ctx.keepMessages": 20,     # 摘要压缩后保留的最近消息条数
    "ctx.keepToolResults": 3,   # 清理旧工具结果时保留的最近条数
    "ctx.trimToSummarize": 4000,  # 送进摘要器的原文上限（tokens）
    "ctx.summaryPrompt": "",    # 留空 = 用框架默认提示词

    # 兜底：输出被截断 / 撞模型窗口（2026-12-01）
    "ctx.continueMax": 2,       # 被 max_tokens 截断后自动续写次数，0 = 关闭
    "ctx.overflowRetry": True,  # 撞窗口时先压一次再重试，而不是直接把报错丢给用户

    # 大结果落盘
    "ctx.spill": True,
    "ctx.spillTokens": 900,
    "ctx.spillHead": 24,
    "ctx.spillTail": 8,

    # 权限与沙箱
    "perm.mode": "workspace-write",   # read-only | workspace-write | danger-full-access
    "perm.approval": "ask",           # ask | never
    "perm.timeout": 120,              # 等用户授权的秒数，超时按拒绝处理
    "perm.allowTools": "",            # 逗号分隔：这些工具不再逐次询问
    "perm.denyCommands": """rm -rf /
rm -rf /*
format c:
format d:
mkfs
:(){ :|:& };:
shutdown
reboot
diskpart
reg delete hklm
del /f /s /q c:
rd /s /q c:""",

    # 命令执行
    "shell.timeout": 60,
    "shell.maxOutput": 20000,

    # 联网搜索与抓取
    "web.provider": "bing",           # bing | searxng | tavily | exa | off
    "web.apiKey": "",
    "web.baseUrl": "",
    "web.maxResults": 8,
    "web.fetchBytes": 1500000,

    # XWiki（实验室 wiki，搬自老项目 C4EAI 的 xwiki_tools.py）
    # baseUrl/user/wiki 是老项目实测值；密码不落代码——留空时回退读
    # 环境变量 XWIKI_PASS，或在本页填一次（只存本机 SQLite）。
    "xwiki.baseUrl": "http://172.24.108.138:8090",
    "xwiki.user": "HaiqiangXie",
    "xwiki.password": "",
    "xwiki.wiki": "xwiki",

    # 模型
    "model.name": settings.model.split(":", 1)[-1],
    "model.temperature": 0.0,
    "model.maxTokens": 0,  # 0 = 供应商默认
    "model.topP": 1.0,

    # MCP 服务器（JSON 数组）：stdio 用 command+args，远程用 url
    "mcp.servers": "",
    "mcp.autoStart": True,

    # 循环（Loop）策略：主对话一轮最多走多少步
    "agent.maxSteps": 120,
    # 子智能体
    "agent.subagents": True,

    # 追加到系统提示的自定义指令（个性化）
    "prompt.append": "",
}

# ---------------- 参数元数据（前端据此渲染） ----------------

SCHEMA: list[dict[str, Any]] = [
    # 工具开关：由「工具」页的开关直接维护，JSON 只是存储格式（不在这里渲染）
    {
        "key": "tools.disabled", "group": "tools", "kind": "text",
        "label": "已关闭的工具",
        "desc": "JSON 数组，存工具全名。由设置里的工具开关维护，手改也生效。",
    },
    # 账户
    {
        "key": "auth.required", "group": "account", "kind": "bool",
        "label": "必须登录才能使用",
        "desc": "关掉时任何人都能直接用（本地工具的主流做法）；打开后未登录只能看到登录页。",
    },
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
        "desc": "summary = 先裁旧工具结果、压力还在再摘要；clear = 只裁不摘要；off = 都不做。",
        "options": [
            ["summary", "先裁后摘要"],
            ["clear", "只裁工具结果"],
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
        "desc": "压缩前置阶段不动最近这几条：正在推进的步骤通常要用到刚拿到的输出。",
    },
    {
        "key": "ctx.prune", "group": "context", "kind": "bool",
        "label": "先裁旧工具结果再摘要",
        "desc": "分层压缩：占用到下面的比例就先裁历史里的大工具输出（不调模型），"
                "压力没解除才摘要。关掉就变成一步到位的摘要。",
    },
    {
        "key": "ctx.pruneAt", "group": "context", "kind": "float",
        "label": "裁剪触发占用比", "min": 0.3, "max": 0.9, "step": 0.05,
        "desc": "要低于「触发压缩的占用比」，否则两个阶段会同时发生，失去分层意义。",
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
        "key": "ctx.continueMax", "group": "context", "kind": "int",
        "label": "截断自动续写", "min": 0, "max": 5, "step": 1, "unit": "次",
        "desc": "回答被输出上限掐断时，自动让模型接着说；0 = 不续写，直接把半截结果给用户。",
    },
    {
        "key": "ctx.overflowRetry", "group": "context", "kind": "bool",
        "label": "撞窗口时自动救场",
        "desc": "请求因上下文超限失败时，先压一次再重试，而不是把 provider 的原始报错直接丢给用户。",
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
    # 权限与沙箱
    {
        "key": "perm.mode", "group": "permission", "kind": "enum",
        "label": "沙箱模式",
        "desc": "只读：禁止写盘与命令；工作区写入：只能改当前分组目录；完全访问：不设文件边界。",
        "options": [
            ["read-only", "只读"],
            ["workspace-write", "工作区写入"],
            ["danger-full-access", "完全访问"],
        ],
    },
    {
        "key": "perm.approval", "group": "permission", "kind": "enum",
        "label": "审批策略",
        "desc": "「逐次询问」会在高风险动作前停下来等你；「从不询问」直接拒绝这些动作（不会静默放行）。",
        "options": [["ask", "逐次询问"], ["never", "从不询问"]],
    },
    {
        "key": "perm.timeout", "group": "permission", "kind": "int",
        "label": "授权等待上限", "min": 30, "max": 600, "step": 10, "unit": "秒",
        "desc": "超时按拒绝处理（fail-closed），工具线程不会一直挂着。",
    },
    {
        "key": "perm.allowTools", "group": "permission", "kind": "text", "advanced": True,
        "label": "免询问工具",
        "desc": "逗号分隔的工具名，例如 files_write,web_search。只跳过询问，不能突破只读模式。",
    },
    {
        "key": "perm.denyCommands", "group": "permission", "kind": "text", "advanced": True,
        "label": "命令拒绝列表",
        "desc": "每行一条，命中任一子串就拒绝执行（大小写不敏感）。这是最后一道闸，不是沙箱替代品。",
    },
    {
        "key": "shell.timeout", "group": "permission", "kind": "int",
        "label": "命令超时", "min": 5, "max": 600, "step": 5, "unit": "秒",
        "desc": "超时会杀掉整个进程树，避免留下后台进程。",
    },
    {
        "key": "shell.maxOutput", "group": "permission", "kind": "int",
        "label": "命令输出上限", "min": 2000, "max": 60000, "step": 1000, "unit": "字符",
        "desc": "超过就截断；更大的结果建议重定向到文件再用 files_read 分段读。",
    },
    # 联网
    {
        "key": "web.provider", "group": "web", "kind": "enum",
        "label": "搜索提供方",
        "desc": "Bing 用 RSS，无需密钥；SearXNG 适合自建；Tavily / Exa 需要 API Key。",
        "options": [
            ["bing", "Bing（无需密钥）"],
            ["searxng", "SearXNG（自建）"],
            ["tavily", "Tavily"],
            ["exa", "Exa"],
            ["off", "关闭联网"],
        ],
    },
    {
        "key": "web.apiKey", "group": "web", "kind": "text", "advanced": True,
        "label": "API Key",
        "desc": "Tavily / Exa 用。只存在本机 SQLite，不会写进日志。",
    },
    {
        "key": "web.baseUrl", "group": "web", "kind": "text", "advanced": True,
        "label": "SearXNG 地址",
        "desc": "例如 http://127.0.0.1:8888；实例需要开启 JSON 输出。",
    },
    {
        "key": "web.maxResults", "group": "web", "kind": "int",
        "label": "每次搜索来源数", "min": 1, "max": 20, "step": 1, "unit": "条",
        "desc": "来源越多上下文越贵。默认 8 条足够回答多数问题。",
    },
    {
        "key": "web.fetchBytes", "group": "web", "kind": "int",
        "label": "网页抓取上限", "min": 100000, "max": 5000000, "step": 100000, "unit": "字节",
        "desc": "只抓公开 HTTP(S)，私有/环回地址会被拒绝（SSRF 防护）。",
    },
    # XWiki
    {
        "key": "xwiki.baseUrl", "group": "xwiki", "kind": "text",
        "label": "XWiki 地址",
        "desc": "REST 根地址（不含 /rest）。留空 = 不启用 XWiki 工具。",
    },
    {
        "key": "xwiki.user", "group": "xwiki", "kind": "text",
        "label": "用户名", "desc": "XWiki 账号（大小写敏感，老项目实测）。",
    },
    {
        "key": "xwiki.password", "group": "xwiki", "kind": "text", "advanced": True,
        "label": "密码",
        "desc": "只存本机 SQLite；留空时回退读环境变量 XWIKI_PASS。",
    },
    {
        "key": "xwiki.wiki", "group": "xwiki", "kind": "text", "advanced": True,
        "label": "Wiki 名", "desc": "默认 xwiki（主 wiki）。",
    },
    # 模型
    {
        # 这里不再写死型号白名单：可选模型由「供应商」页维护（app/providers.py），
        # 由 describe() 动态填 options。否则用户加了自己的模型，会被 enum 校验
        # 默默退回默认值——看起来"保存成功"，实际内核还在跑旧模型。
        "key": "model.name", "group": "model", "kind": "text",
        "label": "对话模型",
        "desc": "在「模型设置 → 供应商」里切换供应商与模型；这里显示当前生效的型号。",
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
    # MCP
    {
        "key": "mcp.autoStart", "group": "mcp", "kind": "bool",
        "label": "启动时自动连接",
        "desc": "打开：进程起来就把配置里的 MCP 服务器拉起。关闭：等你在插件页手动重连。",
    },
    {
        "key": "mcp.servers", "group": "mcp", "kind": "text",
        "label": "服务器配置（JSON）",
        "desc": "数组，每项形如 {\"name\":\"fs\",\"command\":\"npx\",\"args\":[\"-y\",\"@modelcontextprotocol/server-filesystem\",\".\"]}；"
                "远程写 {\"name\":\"x\",\"url\":\"https://…\"}。可选 risk（0/1/2，默认 2 表示每次调用都要审批）。",
    },
    # 子智能体
    {
        "key": "agent.maxSteps", "group": "loop", "kind": "int", "min": 10, "max": 500,
        "label": "单轮最多步数",
        "desc": "一轮里「思考 + 调工具」最多走多少步，到顶就收尾。调大能跑更长的多步任务，也更容易失控。",
    },
    {
        "key": "agent.subagents", "group": "subagents", "kind": "bool",
        "label": "启用子智能体",
        "desc": "给模型一个 task 工具，可以把独立任务整体交给子代理去跑（general-purpose 全工具 / explore 只读），只把报告带回主对话。",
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
    # 模型名以供应商配置为准：用户删了某个模型后，存量值自动落到该供应商第一个
    # 模型，而不是每轮请求都 400（与旧 enum 白名单"退回默认"的语义一致）
    from . import providers

    out["model.name"] = providers.resolve_model(str(out.get("model.name") or ""))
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
    """schema + 当前值。model.name 的 options 由供应商配置动态生成。

    这里是唯一需要动态化的字段：其他参数是固定的滑杆/开关，只有"可选模型"
    会随用户加的供应商变化。动态放在 describe 而不是改模块级 SCHEMA，
    是为了让 SCHEMA 保持"一张静态表"（避免每次请求都重建整份 schema）。
    """
    from . import providers

    cur = values()
    schema: list[dict[str, Any]] = []
    for item in SCHEMA:
        if item["key"] == "model.name":
            options = [[i["model"], f"{i['label']} · {i['provider_name']}"] for i in providers.picker_items()]
            item = {**item, "kind": "enum", "options": options or [[cur["model.name"], cur["model.name"]]]}
        schema.append(item)
    return {"schema": schema, "values": cur}
