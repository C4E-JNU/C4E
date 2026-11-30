"""多模态图片输入测试：三段式中立引用 → adapter → provider wire。

主流核对（源码已核对）：
- MIME 按 magic bytes：ZCode contracts/src/model/image-media.ts:14-44
- 落盘后以引用进模型：dsh attachment-local/src/store.ts:50-53、ZCode localPath
- 非视觉模型占位文本：dsh llm/src/content.ts:79-82
- provider wire 收口在一个 adapter：dsh serialize.ts:74-79、ZCode transform.ts
"""
import base64
import json
import struct
import zlib
from pathlib import Path

import pytest

from app import agent, events, media
from app.config import settings


def _png(width: int = 4, height: int = 3, color: bytes = b"\xff\x00\x00") -> bytes:
    """造一张真实 PNG（用标准库 zlib+struct，不依赖 Pillow）。"""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + color * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "mm.sqlite"))
    monkeypatch.setattr(settings, "workspace", str(tmp_path / "ws"))
    import app.db as db_mod
    db_mod.init_db()
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    return tmp_path


# ---------------- MIME 嗅探 ----------------

def test_sniff_by_magic_bytes():
    assert media.sniff(_png()) == ("image/png", ".png")
    assert media.sniff(b"\xff\xd8\xff\xe0" + b"\x00" * 20) == ("image/jpeg", ".jpg")
    assert media.sniff(b"GIF89a" + b"\x00" * 20) == ("image/gif", ".gif")
    assert media.sniff(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 20) == ("image/webp", ".webp")
    assert media.sniff(b"RIFF\x00\x00\x00\x00JUNK") is None  # 假 WEBP
    assert media.sniff(b"<script>alert(1)</script>") is None  # HTML 不能冒充图片


def test_save_rejects_mismatch_and_oversize(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="不支持"):
        media.save_image(tmp_path / "ws", b"not an image", name="x.png")
    with pytest.raises(ValueError, match="不符"):
        media.save_image(tmp_path / "ws", _png(), name="x.png", media="image/jpeg")
    with pytest.raises(ValueError, match="上限"):
        media.save_image(tmp_path / "ws", b"\x89PNG\r\n\x1a\n" + b"\x00" * (media.MAX_IMAGE_BYTES + 1))


def test_save_and_resolve(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    data = _png(12, 9)
    ref = media.save_image(tmp_path / "ws", data, name="chart.png")
    assert ref.path.startswith(".c4e/images/")
    assert ref.media_type == "image/png"
    assert (ref.width, ref.height) == (12, 9)
    assert media.resolve_image(tmp_path / "ws", ref) == data
    # 目录逃逸防护
    assert media.resolve_image(tmp_path / "ws", {"path": "../secret.txt"}) is None


def test_data_url_roundtrip():
    data = _png()
    url = media.to_data_url(data, "image/png")
    assert media.decode_data_url(url) == (data, "image/png")
    assert media.decode_data_url("data:image/png;base64,!!非法!!") is None
    assert media.decode_data_url("data:image/svg+xml;base64,AA==") is None  # 白名单外


# ---------------- adapter ----------------

def test_to_langchain_messages_with_image(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    data = _png()
    ref = media.save_image(tmp_path / "ws", data, name="看图")
    msgs = [{"role": "user", "parts": [
        {"type": "text", "text": "这张图是什么"},
        {"type": "data-image", "data": {
            "image": ref.path, "mediaType": ref.media_type, "name": ref.name}},
    ]}]
    lc = agent.to_langchain_messages(msgs, workspace=str(tmp_path / "ws"), supports_image=True)
    assert len(lc) == 1
    content = lc[0].content
    assert content[0] == {"type": "text", "text": "这张图是什么"}
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_non_vision_model_gets_placeholder(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    data = _png()
    ref = media.save_image(tmp_path / "ws", data)
    msgs = [{"role": "user", "parts": [
        {"type": "text", "text": "描述一下"},
        {"type": "data-image", "data": {"image": ref.path, "mediaType": ref.media_type}},
    ]}]
    lc = agent.to_langchain_messages(msgs, workspace=str(tmp_path / "ws"), supports_image=False)
    content = lc[0].content
    assert all(b["type"] == "text" for b in content)  # 没有 image_url
    assert any("image omitted" in b["text"] for b in content)


def test_missing_image_degrades_to_text(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    msgs = [{"role": "user", "parts": [
        {"type": "data-image", "data": {"image": ".c4e/images/nope.png"}},
    ]}]
    lc = agent.to_langchain_messages(msgs, workspace=str(tmp_path / "ws"), supports_image=True)
    assert lc[0].content == "[图片不存在或已删除：图片（.c4e/images/nope.png）]"


# ---------------- 事件派生 ----------------

def test_image_event_derives_message_part(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    sid = "s-image"
    t = events.begin_turn(sid, "看图")
    events.append(sid, t["turnId"], events.PART_IMAGE, {
        "path": ".c4e/images/abc.png", "mediaType": "image/png", "name": "图",
    })
    msgs = events.derive_messages(sid)
    assert len(msgs) == 1
    parts = msgs[0]["parts"]
    assert parts[0]["type"] == "text" and parts[0]["text"] == "看图"
    assert parts[1]["type"] == "image" and parts[1]["image"] == ".c4e/images/abc.png"


# ---------------- API ----------------

def test_upload_image_endpoint(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from api.main import app

    _setup(monkeypatch, tmp_path)
    client = TestClient(app)
    r = client.post("/api/files/upload-image", files={
        "file": ("chart.png", _png(8, 6), "image/png"),
    })
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["mediaType"] == "image/png" and d["path"].startswith(".c4e/images/")
    assert d["width"] == 8 and d["height"] == 6
    # 非图片文件被拒
    bad = client.post("/api/files/upload-image", files={
        "file": ("evil.png", b"<script>x</script>", "image/png"),
    })
    assert "error" in bad.json()
