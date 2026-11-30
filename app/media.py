"""图片附件：MIME 嗅探、限额、落盘。

主流对照（源码已核对，取两家共性）
----------------------------------
- MIME 以**字节**为准，不信扩展名与 File.type：
  ZCode contracts/src/model/image-media.ts:14-44 用 magic bytes 检测
  PNG/JPEG/GIF/WebP；dsh attachment/src/types.ts:8 的 ImageMediaType 同款白名单。
- 落盘后再以"引用"进模型，而不是把 base64 塞进会话日志：
  dsh attachment-local/src/store.ts:50-53 内容寻址（sha256 分片）；
  ZCode 大图走 localPath 零拷贝 / artifact URI。
  我们落在工作区 `.c4e/images/`——点目录不进快照、不进文件树，和主流把附件
  放在独立存储区是同一意图（不污染任务产物）。
- 限额：ZCode 单图 20MiB / 每条 8 张 / 边长 2000；dsh 单图 50MiB / 每条 20 张。
  我们取更保守的 ZCode 口径（本地 Agent 够用，且 data URL 会放大 1.33 倍）。
- 非视觉模型不支持图片时：主流两种做法，dsh 用占位文本
  （content.ts:79-82 `[image omitted because this model accepts text only...]`），
  ZCode 请求前拒绝。我们取占位文本——用户已经发了图，直接拒绝会让这一轮白费；
  用占位文本让模型知道"有张图但看不了"，还能继续回答文字部分。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

# magic bytes → media type（逐字对齐 ZCode DetectedImageMediaType）
_MAGIC: list[tuple[bytes, str, str]] = [
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    (b"GIF87a", "image/gif", ".gif"),
    (b"GIF89a", "image/gif", ".gif"),
    (b"RIFF", "image/webp", ".webp"),  # 需再核对 offset 8 的 WEBP
]
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGES_PER_MESSAGE = 8
MAX_IMAGE_DIMENSION = 2000  # 提示性上限：不做重采样，只在审核信息里标注
_BASE64_RE = re.compile(r"^[A-Za-z0-9+/]*={0,2}$")


@dataclass
class ImageRef:
    path: str          # 工作区相对路径（.c4e/images/<sha>.<ext>）
    media_type: str
    size: int
    name: str
    sha256: str
    width: int = 0
    height: int = 0


def sniff(data: bytes) -> tuple[str, str] | None:
    """按 magic bytes 判类型，返回 (media_type, 扩展名)。不认识就 None。"""
    for magic, media, ext in _MAGIC:
        if data.startswith(magic):
            if media == "image/webp":
                if len(data) < 12 or data[8:12] != b"WEBP":
                    continue
            return media, ext
    return None


def decode_data_url(url: str) -> tuple[bytes, str] | None:
    """解析 `data:<mime>;base64,<payload>`，并校验 base64 规范（dsh admission.ts:15-23）。"""
    if not url.startswith("data:"):
        return None
    head, sep, payload = url.partition(",")
    if not sep or ";base64" not in head.lower():
        return None
    media = head[5:].split(";")[0].lower()
    if media not in {"image/png", "image/jpeg", "image/gif", "image/webp"}:
        return None
    payload = payload.strip()
    if not payload or not _BASE64_RE.fullmatch(payload):
        return None
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return None
    # canonical base64：拒绝能解码但不规范的形式（防绕过）
    if base64.b64encode(raw).decode("ascii") != payload:
        return None
    return raw, media


def dimensions(data: bytes, media: str) -> tuple[int, int]:
    """不求助 Pillow，直接读图片头里的宽高（用于提示是否超大）。失败返回 (0,0)。"""
    try:
        if media == "image/png" and len(data) >= 24:
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if media == "image/gif" and len(data) >= 10:
            return int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
        if media == "image/webp" and len(data) >= 30 and data[12:16] == b"VP8X":
            return (
                int.from_bytes(data[24:27], "little") + 1,
                int.from_bytes(data[27:30], "little") + 1,
            )
        if media == "image/jpeg":
            i = 2
            while i < len(data) - 9:
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                    return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
                if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seg = int.from_bytes(data[i + 2:i + 4], "big")
                i += 2 + seg
    except Exception:
        pass
    return 0, 0


def save_image(workspace_root: Path, data: bytes, name: str = "image.png",
               media: str | None = None) -> ImageRef:
    """校验后按 sha256 落盘到工作区 .c4e/images/；重名内容复用，不覆盖。"""
    detected = sniff(data)
    if not detected:
        raise ValueError("不支持的图片格式（仅 PNG / JPEG / GIF / WebP）")
    real_media, ext = detected
    if media and media not in {"image/png", "image/jpeg", "image/gif", "image/webp"}:
        raise ValueError(f"不支持的图片类型：{media}")
    if media and media != real_media:
        raise ValueError(f"文件内容与声明类型不符：声明 {media}，实际 {real_media}")
    if not data:
        raise ValueError("图片是空的")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"单张图片超过 {MAX_IMAGE_BYTES // 1024 // 1024}MB 上限")
    sha = hashlib.sha256(data).hexdigest()
    w, h = dimensions(data, real_media)
    root = Path(workspace_root) / ".c4e" / "images"
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"{sha}{ext}"
    if not target.exists():
        target.write_bytes(data)
    return ImageRef(
        path=f".c4e/images/{target.name}",
        media_type=real_media,
        size=len(data),
        name=Path(name).name[:120],
        sha256=sha,
        width=w,
        height=h,
    )


def resolve_image(workspace_root: Path, ref: dict | ImageRef) -> bytes | None:
    """从工作区读回图片字节，返回 None 表示不可用。

    路径边界 = 工作区根（防目录逃逸），且内容必须真的过 magic bytes 嗅探——
    防止用图片引用偷读任意文件。@路径提及的图片是工作区普通文件（用户特化
    2026-12-01，2026-11-30 的旧语义只放行 .c4e/images/，会把 @提及判成
    "图片不存在"）；.c4e/images/<sha>.png 也是工作区相对路径，天然兼容。
    """
    path = ref.get("path") if isinstance(ref, dict) else ref.path
    if not path:
        return None
    root = Path(workspace_root).resolve()
    target = (root / str(path)).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    try:
        if not target.is_file() or target.stat().st_size > MAX_IMAGE_BYTES:
            return None
        data = target.read_bytes()
    except OSError:
        return None
    return data if sniff(data[:32]) else None


def to_data_url(data: bytes, media: str) -> str:
    return f"data:{media};base64,{base64.b64encode(data).decode('ascii')}"
