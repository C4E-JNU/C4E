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
    # @路径提及的图片是工作区普通文件（用户特化 2026-12-01），也要能读回
    (tmp_path / "ws" / "data").mkdir(exist_ok=True)
    (tmp_path / "ws" / "data" / "shot.png").write_bytes(data)
    assert media.resolve_image(tmp_path / "ws", {"path": "data/shot.png"}) == data
    # 工作区内的非图片文件不能借图片引用偷读
    (tmp_path / "ws" / "data" / "secret.txt").write_text("s", encoding="utf-8")
    assert media.resolve_image(tmp_path / "ws", {"path": "data/secret.txt"}) is None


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
    lc = agent.to_langchain_messages(msgs, workspace=str(tmp_path / "ws"))
    assert len(lc) == 1
    content = lc[0].content
    assert content[0] == {"type": "text", "text": "这张图是什么"}
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_default_multimodal_sends_image(monkeypatch, tmp_path):
    """用户特化：默认多模态，不再按模型名猜能力。"""
    _setup(monkeypatch, tmp_path)
    data = _png()
    ref = media.save_image(tmp_path / "ws", data)
    msgs = [{"role": "user", "parts": [
        {"type": "data-image", "data": {"image": ref.path, "mediaType": ref.media_type}},
    ]}]
    lc = agent.to_langchain_messages(msgs, workspace=str(tmp_path / "ws"))
    assert any(b["type"] == "image_url" for b in lc[0].content)


def test_ocr_fallback_replaces_image_with_text(monkeypatch, tmp_path):
    """OCR 降级（用户特化）：image_as_text 里的引用换成文字块。"""
    _setup(monkeypatch, tmp_path)
    data = _png()
    ref = media.save_image(tmp_path / "ws", data)
    msgs = [{"role": "user", "parts": [
        {"type": "data-image", "data": {"image": ref.path, "mediaType": ref.media_type}},
    ]}]
    lc = agent.to_langchain_messages(msgs, workspace=str(tmp_path / "ws"),
                                     image_as_text={ref.path: "[图片 OCR 文字]"})
    content = lc[0].content
    text = content if isinstance(content, str) else content[0]["text"]
    assert "[图片 OCR 文字]" in text


def test_missing_image_degrades_to_text(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    msgs = [{"role": "user", "parts": [
        {"type": "data-image", "data": {"image": ".c4e/images/nope.png"}},
    ]}]
    lc = agent.to_langchain_messages(msgs, workspace=str(tmp_path / "ws"))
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


# ---------------- OCR 降级（用户特化） ----------------

def test_ocr_error_detection_is_narrow():
    from app import ocr
    assert ocr.is_image_unsupported(Exception("image_url is not supported"))
    assert ocr.is_image_unsupported(Exception("Model does not support image input"))
    assert ocr.is_image_unsupported(Exception("UNSUPPORTED_CONTENT: image"))
    # 其他错误不能误判成能力问题
    assert not ocr.is_image_unsupported(Exception("connection timeout"))
    assert not ocr.is_image_unsupported(Exception("insufficient quota"))
    assert not ocr.is_image_unsupported(Exception("content policy violation"))


def test_ocr_available_and_fallback_text():
    from app import ocr
    assert ocr.available() is True  # rapidocr-onnxruntime 已装
    ok_text = ocr.build_fallback_text("chart.png", "第一章\n销售额 100", True)
    assert "OCR" in ok_text and "销售额 100" in ok_text
    no_text = ocr.build_fallback_text("pure.png", "", True)
    assert "未识别出文字" in no_text
    failed = ocr.build_fallback_text("x.png", "", False)
    assert "image omitted" in failed


def test_ocr_real_recognizes_text(monkeypatch, tmp_path):
    """真实 OCR：渲染一张带字的图，识别出的文字非空。用 Pillow 若可用，否则跳过。"""
    from app import ocr
    import importlib.util
    if not importlib.util.find_spec("PIL"):
        pytest.skip("Pillow 未安装，跳过真实 OCR 测试")
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (240, 60), "white")
    draw = ImageDraw.Draw(img)
    draw.text((10, 20), "HELLO OCR", fill="black")
    buf = __import__("io").BytesIO()
    img.save(buf, format="PNG")
    text, ok = ocr.image_to_text(buf.getvalue())
    assert ok is True
    assert "HELLO" in text.upper()


# ---------------- @路径 图片提及（用户特化主要入口） ----------------

def test_extract_image_mentions_from_at_path(monkeypatch, tmp_path):
    """@路径 指向图片 → 提取为图片引用；指向文本文件 → 不提取。"""
    _setup(monkeypatch, tmp_path)
    from api.main import _extract_image_mentions

    ws = tmp_path / "ws"
    (ws / "data").mkdir(parents=True, exist_ok=True)
    (ws / "data" / "chart.png").write_bytes(_png(10, 8))
    (ws / "data" / "notes.md").write_text("# 笔记", encoding="utf-8")

    hits = _extract_image_mentions("看下 @data/chart.png 这张图", str(ws))
    assert len(hits) == 1
    assert hits[0]["image"] == "data/chart.png"
    assert hits[0]["mediaType"] == "image/png"
    assert hits[0]["width"] == 10 and hits[0]["height"] == 8

    # 文本文件不是图片
    assert _extract_image_mentions("读 @data/notes.md", str(ws)) == []
    # 不存在的路径不提取
    assert _extract_image_mentions("看 @data/ghost.png", str(ws)) == []
    # 无 @ 不提取
    assert _extract_image_mentions("普通文本", str(ws)) == []


def test_extract_image_mentions_with_spaces(monkeypatch, tmp_path):
    """带空格的文件名（上传去重生成的 "名字 (1).png"）也能命中。"""
    _setup(monkeypatch, tmp_path)
    from api.main import _extract_image_mentions

    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "报告 (1).png").write_bytes(_png())
    hits = _extract_image_mentions("看 @报告 (1).png 谢谢", str(ws))
    assert len(hits) == 1
    assert hits[0]["image"] == "报告 (1).png"


def test_extract_image_mentions_blocks_escape(monkeypatch, tmp_path):
    """@../ 越界路径必须被 resolve_in 拒绝，不能读工作区外的图。"""
    _setup(monkeypatch, tmp_path)
    from api.main import _extract_image_mentions

    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside.png"
    outside.write_bytes(_png())
    assert _extract_image_mentions("看 @../outside.png", str(ws)) == []


# ---------------- read_image 工具（用户特化） ----------------

def test_read_image_tool(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    from app import paths, tools

    # 工具的 _workspace 走 ContextVar（paths.set_cwd），不能用 os.chdir（会污染其他测试）
    token = paths.set_cwd(str(tmp_path / "ws"))
    try:
        (tmp_path / "ws" / "shot.png").write_bytes(_png(6, 4))
        out = tools.read_image.invoke({"path": "shot.png"})
        assert "shot.png" in out and "image/png" in out and "6x4" in out

        # 非图片拒绝
        (tmp_path / "ws" / "t.txt").write_text("hi", encoding="utf-8")
        assert "不是图片" in tools.read_image.invoke({"path": "t.txt"})
        assert "不是文件" in tools.read_image.invoke({"path": "ghost.png"})
    finally:
        paths.reset_cwd(token)
