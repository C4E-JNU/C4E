"""模型供应商：多提供方 + 自定义端点 + 模型清单。

为什么改成"供应商"而不是一个 model.name
------------------------------------------
原来内核只认 `ChatDeepSeek` + 两个型号白名单，用户想接自己的中转站、想用
月之暗面/智谱/硅基流动，只能改代码。这不是"配置"，是硬编码。

主流形态（2026-12 核对 Cherry Studio / Chatbox / Open WebUI / LobeChat）：
左侧供应方列表，右侧「API 域名（base URL）+ API 密钥 + 模型清单」，
模型 id 允许手填，底部一个"测试连接"。本模块按这个形态做数据层。

协议选择
--------
DeepSeek / 月之暗面 / 智谱 / 阿里百炼 / xAI / 硅基流动 / OpenRouter / Ollama
都提供 **OpenAI 兼容端点**，所以不需要"一家一个 adapter"——一个 ChatOpenAI
配不同 base_url 就够。Anthropic 原生协议与 Gemini 原生协议不是 OpenAI 兼容，
本项目不接（要接得引入 langchain-anthropic / langchain-google-genai 两个依赖，
而用户没有指定要用它们；真要用可以填它们的 OpenAI 兼容网关地址）。

唯一保留的专属 adapter 是 DeepSeek 官方：`langchain-deepseek` 已经在依赖里，
它能正确处理 DeepSeek 的 reasoning 字段，属于"能跑优先"，不是排他设计。

密钥怎么存（诚实说明）
----------------------
`data/providers.json` 本地明文（文件权限收到 600），`data/` 整体在 .gitignore 里，
不会进仓库。这与桌面客户端的主流做法一致（它们也是本地明文或本地加密存储）。
接口返回一律脱敏：只给 `has_key` 和 `sk-****abcd`，密钥不会在网络上反复传，
也不会进日志。要更强的保护得接系统钥匙串（keyring），那是另一件事。

用户特化：多供应商可编辑。dsh / ZCode 都是单一供应商绑定（见 README）。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .config import settings

# ---------------- 预设 ----------------
# 只是"省打字"：地址取各家公开文档，用户随时可以改。写错也不会锁死，
# 因为保存前会做一次 测试连接，页面上能看到真实报错。

PRESETS: list[dict[str, Any]] = [
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "client": "deepseek",
        "base_url": "https://api.deepseek.com/v1",
        "desc": "官方 API｜一般聊天与代码表现强，性价比高",
        "models": [
            {"id": "deepseek-flash", "label": "DeepSeek-V4.1-Flash（多模态）"},
            {"id": "deepseek-v4-pro", "label": "DeepSeek-V4-Pro（纯文本）"},
        ],
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "client": "openai",
        "base_url": "https://api.openai.com/v1",
        "desc": "官方 API｜工具调用稳定，价格较高",
        "models": [{"id": "gpt-4o-mini", "label": "gpt-4o-mini"}],
    },
    {
        "id": "dashscope",
        "name": "阿里云百炼",
        "client": "openai",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "desc": "OpenAI 兼容模式｜Qwen 系列，长上下文便宜",
        "models": [{"id": "qwen-plus", "label": "qwen-plus"}],
    },
    {
        "id": "zhipu",
        "name": "智谱 GLM",
        "client": "openai",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "desc": "OpenAI 兼容｜GLM 系列，中文场景多",
        "models": [{"id": "glm-4-plus", "label": "glm-4-plus"}],
    },
    {
        "id": "kimi",
        "name": "月之暗面 Kimi",
        "client": "openai",
        "base_url": "https://api.moonshot.cn/v1",
        "desc": "OpenAI 兼容｜长文本见长",
        "models": [{"id": "moonshot-v1-128k", "label": "moonshot-v1-128k"}],
    },
    {
        "id": "xai",
        "name": "xAI",
        "client": "openai",
        "base_url": "https://api.x.ai/v1",
        "desc": "OpenAI 兼容｜Grok 系列",
        "models": [{"id": "grok-2-latest", "label": "grok-2-latest"}],
    },
    {
        "id": "siliconflow",
        "name": "硅基流动",
        "client": "openai",
        "base_url": "https://api.siliconflow.cn/v1",
        "desc": "OpenAI 兼容｜聚合多家开源模型，价格低",
        "models": [],
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "client": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "desc": "OpenAI 兼容｜一个 key 走多家，适合对比",
        "models": [],
    },
    {
        "id": "ollama",
        "name": "Ollama（本机）",
        "client": "openai",
        "base_url": "http://127.0.0.1:11434/v1",
        "desc": "本地模型｜不联网，密钥随便填（如 ollama）",
        "models": [{"id": "qwen3:8b", "label": "qwen3:8b"}],
    },
    {
        "id": "custom",
        "name": "自定义",
        "client": "openai",
        "base_url": "",
        "desc": "任何 OpenAI 兼容端点｜中转站、公司网关都填这里",
        "models": [],
    },
]

# 预设里没有 client 字段时按 OpenAI 兼容处理
DEFAULT_CLIENT = "openai"
MASK_TAIL = 4


# ---------------- 落盘 ----------------

def _data_dir() -> Path:
    return Path(settings.data_dir)


def path() -> Path:
    return _data_dir() / "providers.json"


def _first_model_name() -> tuple[str, str]:
    """初始 active：优先沿用 config 里的 FW2_MODEL（格式 provider:model 或纯 model）。"""
    raw = (settings.model or "").strip()
    if ":" in raw:
        provider, model = raw.split(":", 1)
        return provider, model
    return "deepseek", raw or "deepseek-flash"


def _default_doc() -> dict[str, Any]:
    provider, model = _first_model_name()
    providers: list[dict[str, Any]] = []
    for p in PRESETS:
        item = {
            "id": p["id"],
            "name": p["name"],
            "client": p.get("client", DEFAULT_CLIENT),
            "base_url": p["base_url"],
            "desc": p.get("desc", ""),
            "api_key": "",
            "enabled": p["id"] == provider,
            "models": [dict(m) for m in p.get("models", [])],
        }
        # 环境变量里的官方密钥直接落进 DeepSeek 预设，老用户不用重配一遍
        if p["id"] == "deepseek" and settings.deepseek_api_key:
            item["api_key"] = settings.deepseek_api_key
        providers.append(item)
    # active 指向的 provider 若不在预设里（用户自定义过），补一个
    if provider not in {p["id"] for p in providers}:
        providers.append({
            "id": provider, "name": provider, "client": DEFAULT_CLIENT,
            "base_url": "", "desc": "", "api_key": "", "enabled": True, "models": [{"id": model, "label": model}],
        })
    return {"version": 1, "active": {"provider": provider, "model": model}, "providers": providers}


def _read() -> dict[str, Any]:
    p = path()
    if not p.exists():
        doc = _default_doc()
        _write(doc)
        return doc
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # 手改坏了不要连累启动：退回默认并保留坏文件改名，方便用户自己看
        try:
            p.rename(p.with_suffix(".broken.json"))
        except OSError:
            pass
        doc = _default_doc()
        _write(doc)
        return doc
    if not isinstance(doc, dict) or not isinstance(doc.get("providers"), list):
        doc = _default_doc()
        _write(doc)
    return doc


def _write(doc: dict[str, Any]) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    try:
        os.chmod(p, 0o600)  # 里面是密钥；Windows 上 chmod 只影响只读位，忽略失败
    except OSError:
        pass


# ---------------- 读 ----------------

def load() -> dict[str, Any]:
    return _read()


def by_id(provider_id: str) -> dict[str, Any] | None:
    for p in _read()["providers"]:
        if p.get("id") == provider_id:
            return p
    return None


def active() -> dict[str, Any]:
    """当前选中的 provider + model（找不到就退回第一个可用的）。"""
    doc = _read()
    act = doc.get("active") or {}
    pid = act.get("provider")
    model = act.get("model")
    p = by_id(pid) if pid else None
    if p is None:
        p = next((x for x in doc["providers"] if x.get("models")), doc["providers"][0])
        model = (p.get("models") or [{}])[0].get("id")
    ids = [m.get("id") for m in p.get("models") or []]
    if model not in ids:
        model = ids[0] if ids else (model or "")
    return {**p, "model": model}


def resolve_model(name: str) -> str:
    """把 settings 里的 model.name 校正到"当前 provider 里真实存在"的模型。

    这样做的好处：用户删掉一个模型后，存量配置不会每轮 400，而是自动落到
    该 provider 的第一个模型（与 old enum 白名单"退回默认"的语义一致）。
    """
    name = (name or "").strip()
    p = active()
    ids = [m.get("id") for m in p.get("models") or []]
    if name and name in ids:
        return name
    if name and not ids:
        return name  # 用户手填了模型还没同步清单：尊重输入
    return p.get("model") or (ids[0] if ids else "")


def spec(model_name: str | None = None) -> dict[str, Any]:
    """给内核用的完整连接参数（含明文密钥，只在进程内使用）。"""
    p = active()
    return {
        "client": p.get("client") or DEFAULT_CLIENT,
        "base_url": (p.get("base_url") or "").strip(),
        "api_key": (p.get("api_key") or "").strip(),
        "model": model_name or p.get("model") or "",
        "provider_id": p.get("id"),
        "provider_name": p.get("name"),
    }


def revision() -> str:
    """配置指纹：密钥/地址/模型任一处变了，agent 缓存必须重建。"""
    doc = _read()
    blob = json.dumps(doc, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


def has_key() -> bool:
    return bool((active().get("api_key") or "").strip())


# ---------------- 写 ----------------

def _mask(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "•" * len(key)
    return f"{key[:4]}{'•' * 6}{key[-MASK_TAIL:]}"


def describe() -> dict[str, Any]:
    """给前端的脱敏视图：绝不返回明文密钥。"""
    doc = _read()
    act = active()
    providers = []
    for p in doc["providers"]:
        key = (p.get("api_key") or "").strip()
        providers.append({
            "id": p.get("id"),
            "name": p.get("name") or p.get("id"),
            "client": p.get("client") or DEFAULT_CLIENT,
            "base_url": p.get("base_url") or "",
            "desc": p.get("desc") or "",
            "enabled": bool(p.get("enabled", True)),
            "has_key": bool(key),
            "key_masked": _mask(key),
            "models": [{"id": m.get("id"), "label": m.get("label") or m.get("id")} for m in p.get("models") or []],
        })
    return {
        "providers": providers,
        "active": {"provider": act.get("id"), "model": act.get("model")},
        # 底部模型选择器的选项：启用且有密钥的家的全部模型。
        # 放这里而不是让前端自己拼：过滤规则（enabled + 有没有密钥）只该有一处。
        "picker": picker_items(),
        "revision": revision(),
    }


def _clean_models(raw: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for m in raw if isinstance(raw, list) else []:
        if isinstance(m, str):
            mid, label = m.strip(), m.strip()
        elif isinstance(m, dict):
            mid = str(m.get("id") or "").strip()
            label = str(m.get("label") or mid).strip()
        else:
            continue
        if not mid or mid in seen:
            continue
        seen.add(mid)
        out.append({"id": mid[:120], "label": (label or mid)[:160]})
    return out[:60]


def save(payload: dict[str, Any]) -> dict[str, Any]:
    """接受前端整份提交。

    密钥的三态（这是最容易写错的地方）：
    - 字段**不存在** → 保留原值（前端没动这个输入框）
    - 值是掩码（含 "•"）→ 保留原值（前端把 placeholder 当值传上来了）
    - 值是空串 → 显式清除（用户点了"移除密钥"）
    - 其它 → 覆盖
    把"空串"也当成"不改"，用户就永远删不掉一个填错的密钥。
    """
    old = {p.get("id"): p for p in _read()["providers"]}
    incoming = payload.get("providers")
    if not isinstance(incoming, list):
        raise ValueError("providers 必须是数组")
    providers: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in incoming:
        if not isinstance(raw, dict):
            continue
        pid = str(raw.get("id") or "").strip()
        if not pid or pid in seen:
            continue
        seen.add(pid)
        if "api_key" not in raw:
            key = (old.get(pid, {}).get("api_key") or "").strip()
        else:
            key = str(raw.get("api_key") or "").strip()
            if "•" in key:  # 掩码：前端没有真密钥，别把占位符存进去
                key = (old.get(pid, {}).get("api_key") or "").strip()
        providers.append({
            "id": pid[:60],
            "name": str(raw.get("name") or pid)[:60],
            "client": str(raw.get("client") or DEFAULT_CLIENT)[:20],
            "base_url": str(raw.get("base_url") or "").strip()[:300],
            "desc": str(raw.get("desc") or "")[:200],
            "api_key": key[:400],
            "enabled": bool(raw.get("enabled", True)),
            "models": _clean_models(raw.get("models")),
        })
    if not providers:
        raise ValueError("至少要保留一个供应商")
    act = payload.get("active") if isinstance(payload.get("active"), dict) else {}
    pid = str(act.get("provider") or providers[0]["id"])
    if pid not in seen:
        pid = providers[0]["id"]
    target = next(p for p in providers if p["id"] == pid)
    ids = [m["id"] for m in target["models"]]
    model = str(act.get("model") or "")
    if model not in ids:
        model = ids[0] if ids else model
    doc = {"version": 1, "active": {"provider": pid, "model": model}, "providers": providers}
    _write(doc)
    return describe()


def set_active(provider_id: str, model: str) -> dict[str, Any]:
    doc = _read()
    p = next((x for x in doc["providers"] if x.get("id") == provider_id), None)
    if p is None:
        raise ValueError(f"没有供应商 `{provider_id}`")
    ids = [m.get("id") for m in p.get("models") or []]
    if ids and model not in ids:
        raise ValueError(f"供应商 `{provider_id}` 下没有模型 `{model}`")
    doc["active"] = {"provider": provider_id, "model": model}
    _write(doc)
    return describe()


def picker_items() -> list[dict[str, str]]:
    """模型选择器的选项：只列启用且填了密钥的供应商（没密钥的选了也跑不动）。"""
    out: list[dict[str, str]] = []
    for p in _read()["providers"]:
        if not p.get("enabled", True) or not (p.get("api_key") or "").strip():
            continue
        for m in p.get("models") or []:
            out.append({
                "provider": p["id"],
                "provider_name": p.get("name") or p["id"],
                "model": m.get("id"),
                "label": m.get("label") or m.get("id"),
                # 全名给选择器做唯一键：不同供应商可能有同名模型
                "value": f"{p['id']}:{m.get('id')}",
            })
    return out


def prompt_section() -> str:
    """系统提示里的一句事实：当前跑在哪个供应商的哪个模型上。

    模型自报"我是 GPT-4"，但实际跑在 DeepSeek 上——加这一句能减少胡说。
    """
    p = active()
    if not p.get("id"):
        return ""
    return (
        "## 运行环境\n\n"
        f"当前模型：{p.get('model')}（供应商 {p.get('name') or p.get('id')}）。"
        "被问到「你是谁」时按这个回答，不要按训练数据臆测。"
    )
