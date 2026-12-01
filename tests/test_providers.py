"""模型供应商：多提供方配置、密钥脱敏、模型清单、切换与连接测试。

这一层是"用户特化"（原实现绑定单一 DeepSeek + 两个型号白名单），
但**协议上是主流**：OpenAI 兼容端点 + 自定义 base_url，和 Cherry Studio /
Chatbox / Open WebUI 的做法一致。Anthropic / Gemini 原生协议不接（见 providers.py 说明）。

测的重点不是"配置能存"，而是四个容易出事的地方：
1. 密钥不能被 GET 接口吐回去（明文回传 = 浏览器、日志、截屏三处泄漏面）
2. 前端只传掩码/空串时不能把已存的密钥覆盖成空
3. 切换供应商后 base_url / client 必须真的跟着变（否则界面显示 A、实际跑 B）
4. 删掉一个模型后，存量的 model.name 要自动落到可用模型，而不是每轮 400
"""
import httpx
import pytest

from app import providers, settings_store
from app.config import settings as app_settings


@pytest.fixture()
def box(tmp_path, monkeypatch):
    """隔离的 data 目录 + 固定的环境密钥，避免读写真实 data/providers.json。"""
    monkeypatch.setattr(app_settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(app_settings, "deepseek_api_key", "sk-test-abcdef123456")
    monkeypatch.setattr(app_settings, "model", "deepseek:deepseek-flash")
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _deepseek(doc):
    return next(p for p in doc["providers"] if p["id"] == "deepseek")


# ---------------- 默认配置 ----------------

def test_default_doc_has_presets_and_env_key(box):
    doc = providers.load()
    assert len(doc["providers"]) >= 8
    assert doc["active"] == {"provider": "deepseek", "model": "deepseek-flash"}
    # 环境变量里的官方密钥自动落进预设：老用户升级后不用重配一遍
    assert _deepseek(doc)["api_key"] == "sk-test-abcdef123456"
    # 预设里的地址是能直接用的形态
    assert _deepseek(doc)["base_url"].startswith("https://api.deepseek.com")
    assert providers.has_key() is True


def test_default_doc_honours_provider_prefixed_model(box, monkeypatch):
    monkeypatch.setattr(app_settings, "model", "kimi:moonshot-v1-128k")
    doc = providers.load()
    assert doc["active"] == {"provider": "kimi", "model": "moonshot-v1-128k"}
    assert next(p for p in doc["providers"] if p["id"] == "kimi")["enabled"] is True


# ---------------- 脱敏 ----------------

def test_describe_never_leaks_plaintext_key(box):
    out = providers.describe()
    blob = str(out)
    assert "sk-test-abcdef123456" not in blob
    ds = _deepseek(out)
    assert ds["has_key"] is True
    assert ds["key_masked"].startswith("sk-t")
    assert "•" in ds["key_masked"]
    # 返回值里根本没有 api_key 字段：少一个字段就少一条泄漏路径
    assert "api_key" not in ds


# ---------------- 保存 ----------------

def test_save_keeps_key_when_field_missing_or_masked(box):
    # 1) 字段不存在 = 前端没动这个输入框 → 保留
    doc = providers.describe()
    for p in doc["providers"]:
        p.pop("api_key", None)
    out = providers.save({"providers": doc["providers"], "active": doc["active"]})
    assert _deepseek(out)["has_key"] is True

    # 2) 掩码回传（前端把 placeholder 当值传上来）也不能覆盖
    doc2 = providers.describe()
    for p in doc2["providers"]:
        p["api_key"] = p["key_masked"] if p["id"] == "deepseek" else ""
    out2 = providers.save({"providers": doc2["providers"], "active": doc2["active"]})
    assert _deepseek(out2)["has_key"] is True
    assert providers.spec()["api_key"] == "sk-test-abcdef123456"


def test_save_empty_string_clears_key(box):
    """空串是"显式清除"。如果也当成"不改"，用户就永远删不掉填错的密钥。"""
    doc = providers.describe()
    for p in doc["providers"]:
        p["api_key"] = "" if p["id"] == "deepseek" else None
    out = providers.save({"providers": doc["providers"], "active": doc["active"]})
    assert _deepseek(out)["has_key"] is False
    assert providers.has_key() is False


def test_save_new_key_replaces_old(box):
    doc = providers.describe()
    for p in doc["providers"]:
        p["api_key"] = "sk-brand-new-key-9999" if p["id"] == "deepseek" else ""
    out = providers.save({"providers": doc["providers"], "active": doc["active"]})
    assert _deepseek(out)["key_masked"].endswith("9999")
    assert providers.spec()["api_key"] == "sk-brand-new-key-9999"


def test_save_dedups_and_caps_models(box):
    doc = providers.describe()
    ds = _deepseek(doc)
    ds["models"] = [{"id": "a", "label": "A"}, {"id": "a", "label": "A2"}, {"id": "", "label": "空"}]
    ds["models"] += [{"id": f"m{i}", "label": f"M{i}"} for i in range(80)]
    ds["api_key"] = ""
    out = providers.save({"providers": doc["providers"], "active": doc["active"]})
    ids = [m["id"] for m in _deepseek(out)["models"]]
    assert ids.count("a") == 1 and "" not in ids
    assert len(ids) == 60  # 上限，防止手滑贴进一整份模型表


def test_save_rejects_empty_providers(box):
    with pytest.raises(ValueError, match="至少要保留一个"):
        providers.save({"providers": []})


# ---------------- 切换 ----------------

def test_set_active_switches_client_and_base_url(box):
    doc = providers.describe()
    # 给 kimi 填个密钥，否则 picker 里看不到它
    for p in doc["providers"]:
        if p["id"] == "kimi":
            p["api_key"] = "sk-kimi-1"
        elif p["id"] != "deepseek":
            p["api_key"] = ""
    providers.save({"providers": doc["providers"], "active": doc["active"]})

    providers.set_active("kimi", "moonshot-v1-128k")
    spec = providers.spec()
    assert spec["provider_id"] == "kimi"
    assert spec["client"] == "openai"  # 非 DeepSeek 一律走 OpenAI 兼容客户端
    assert "moonshot" in spec["base_url"]


def test_set_active_rejects_unknown_model(box):
    with pytest.raises(ValueError, match="没有模型"):
        providers.set_active("deepseek", "gpt-4o")
    with pytest.raises(ValueError, match="没有供应商"):
        providers.set_active("nope", "x")


def test_picker_only_lists_configured_providers(box):
    doc = providers.describe()
    for p in doc["providers"]:
        p["api_key"] = ""  # 全清空
    providers.save({"providers": doc["providers"], "active": doc["active"]})
    assert providers.picker_items() == []

    # 只给 deepseek 填：选择器里就只该有它的两个模型
    doc2 = providers.describe()
    for p in doc2["providers"]:
        p["api_key"] = "sk-x" if p["id"] == "deepseek" else ""
    providers.save({"providers": doc2["providers"], "active": doc2["active"]})
    items = providers.picker_items()
    assert {i["provider"] for i in items} == {"deepseek"}
    assert all(i["value"].startswith("deepseek:") for i in items)


# ---------------- 与内核参数的一致性 ----------------

def test_resolve_model_falls_back_when_removed(box):
    # 存量值指向一个已不存在的模型：应落到该供应商的第一个模型，而不是原样返回
    assert providers.resolve_model("已经删掉的型号") == "deepseek-flash"
    assert providers.resolve_model("deepseek-v4-pro") == "deepseek-v4-pro"
    assert providers.resolve_model("") == "deepseek-flash"


def test_settings_store_corrects_stale_model_name(box):
    settings_store.update({"model.name": "不存在的型号"})
    assert settings_store.values()["model.name"] == "deepseek-flash"


def test_settings_schema_options_follow_providers(box):
    doc = settings_store.describe()
    item = next(i for i in doc["schema"] if i["key"] == "model.name")
    assert item["kind"] == "enum"
    assert [o[0] for o in item["options"]] == ["deepseek-flash", "deepseek-v4-pro"]


def test_revision_changes_when_config_changes(box):
    before = providers.revision()
    doc = providers.describe()
    _deepseek(doc)["base_url"] = "https://relay.example.com/v1"
    providers.save({"providers": doc["providers"], "active": doc["active"]})
    assert providers.revision() != before


def test_prompt_section_states_running_model(box):
    text = providers.prompt_section()
    assert "deepseek-flash" in text and "DeepSeek" in text


def test_corrupted_file_falls_back(box, tmp_path):
    p = providers.path()
    p.write_text("{ not json", encoding="utf-8")
    doc = providers.load()
    assert doc["active"]["provider"] == "deepseek"
    # 坏文件留一份副本，方便用户自己看而不是被静默删掉
    assert list(p.parent.glob("providers.broken*"))


# ---------------- API 层（含连接测试） ----------------

class _FakeResp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text or ""

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class _FakeClient:
    """替身 httpx.AsyncClient：只实现 test_provider 用到的那两个成员。"""

    last: dict = {}

    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, headers=None):
        _FakeClient.last = {"url": url, "headers": headers or {}}
        return _FakeClient.response


@pytest.fixture()
def api(box, monkeypatch):
    from fastapi.testclient import TestClient

    import api.main as main

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    return TestClient(main.app)


def test_api_list_and_active(api):
    d = api.get("/api/providers").json()
    assert d["active"]["provider"] == "deepseek"
    assert len(d["picker"]) == 2
    r = api.post("/api/providers/active", json={"provider": "deepseek", "model": "deepseek-v4-pro"})
    assert r.status_code == 200
    assert r.json()["active"]["model"] == "deepseek-v4-pro"
    # 内核参数同步：否则界面显示 A、实际跑 B
    assert settings_store.values()["model.name"] == "deepseek-v4-pro"

    bad = api.post("/api/providers/active", json={"provider": "deepseek", "model": "x"})
    assert bad.status_code == 400


def test_api_test_connection_success(api):
    _FakeClient.response = _FakeResp(200, {"data": [{"id": "deepseek-flash"}, {"id": "deepseek-v4-pro"}]})
    out = api.post("/api/providers/test", json={"provider": "deepseek"}).json()
    assert out["ok"] is True and out["models"] == ["deepseek-flash", "deepseek-v4-pro"]
    # 只传 provider 时用库里存的地址与密钥，不该报"先填地址"
    assert _FakeClient.last["url"] == "https://api.deepseek.com/v1/models"
    assert _FakeClient.last["headers"]["Authorization"].startswith("Bearer sk-")


def test_api_test_connection_errors(api):
    _FakeClient.response = _FakeResp(401, None, "unauthorized")
    assert api.post("/api/providers/test", json={"provider": "deepseek"}).json()["ok"] is False

    _FakeClient.response = _FakeResp(404, None, "not found")
    out = api.post("/api/providers/test", json={"provider": "deepseek"}).json()
    assert out["ok"] is False and "/v1" in out["detail"]

    _FakeClient.response = _FakeResp(200, None, "<html>")
    out = api.post("/api/providers/test", json={"provider": "deepseek"}).json()
    assert out["ok"] is False and "JSON" in out["detail"]

    # 非法协议直接拒（不把 file:// 交给 httpx）
    out = api.post("/api/providers/test", json={"provider": "deepseek", "base_url": "file:///etc/passwd"}).json()
    assert out["ok"] is False and "http" in out["detail"]
