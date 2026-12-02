# -*- coding: utf-8 -*-
"""浏览器控制 + 电脑操控 —— 对齐主流 agent 的 computer use 能力。

主流对照（决定这里的形状）
--------------------------
- Anthropic computer use 参考实现（20250124 beta）：**单个工具、多个 action**
  （screenshot / click / type / key / scroll），坐标基于截图像素；执行前走权限审批。
- Claude Code 的浏览器操控走 Chrome DevTools Protocol；主流开源 agent（如
  browser-use）选 Playwright——跨浏览器、selector 稳定、带 DOM 文本可读。
- 本项目的架构约束（与 read_image 一致）：OpenAI-compatible API 的工具结果
  只收纯文本，所以截图落盘 `.c4e/images/`，画面文字用 RapidOCR 提取随文本
  返回；多模态模型也能用 read_image / @ 提及进一步看图。

风险分级（app/permissions.py RISK 表）：
- computer：2 级（与 shell_run 同级——能移动鼠标等于能操作一切）
- browser：1 级（导航/读取有联网副作用，但作用域限于 agent 自己的浏览器实例）
"""
from __future__ import annotations

import io
import threading
import time
from typing import Any

from . import paths

# ---------------- 电脑操控（pyautogui，延迟加载） ----------------

SCREENSHOT_MAX = 1280  # 长边上限：截屏原分辨率动辄 2K，OCR 与落盘都按此缩放


def _shot_bytes(img: Any) -> bytes:
    """PIL Image → PNG bytes（长边缩到 SCREENSHOT_MAX，灰底小图足够定位）。"""
    from PIL import Image

    w, h = img.size
    scale = SCREENSHOT_MAX / max(w, h)
    if scale < 1:
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _save_and_ocr(data: bytes, name: str) -> str:
    """截图落盘 + OCR，返回给模型的文本（与 read_image 的信息量对齐）。"""
    from app import media as _media

    ref = _media.save_image(paths.workspace_root(), data, name=name)
    from app import ocr as _ocr

    text, ok = _ocr.image_to_text(data)
    lines = [f"截图已保存：{ref.path}（{ref.media_type}，{ref.size} 字节）"]
    lines.append(ok and (text.strip() or "（OCR 没有识别到文字）") or "（OCR 不可用）")
    return "\n".join(lines)


def computer(action: str, coordinate: list[int] | None = None,
             text: str | None = None, scroll_amount: int = 3,
             duration: float = 0.5) -> dict[str, Any]:
    """电脑操控（pyautogui）。action 取值：
    screenshot / click / double_click / right_click / type / key / scroll / move / wait。
    coordinate 是 [x, y] 像素坐标（基于 screenshot 返回的缩放图自行换算）。
    """
    try:
        import pyautogui  # 延迟导入：无显示环境（服务器）导入即崩，报错要可读

        pyautogui.FAILSAFE = True  # 鼠标甩到左上角 = 紧急中止（pyautogui 主流安全机制）
        if action == "screenshot":
            import mss

            with mss.mss() as s:
                shot = s.grab(s.monitors[0])
                from PIL import Image

                img = Image.frombytes("RGB", shot.size, shot.rgb)
            return {"status": "ok", "detail": _save_and_ocr(_shot_bytes(img), "screen.png")}
        if action == "click":
            if not coordinate or len(coordinate) != 2:
                return {"error": "click 需要 coordinate=[x,y]"}
            pyautogui.click(int(coordinate[0]), int(coordinate[1]))
            return {"status": "ok", "detail": f"已单击 ({coordinate[0]}, {coordinate[1]})"}
        if action == "double_click":
            if not coordinate or len(coordinate) != 2:
                return {"error": "double_click 需要 coordinate=[x,y]"}
            pyautogui.doubleClick(int(coordinate[0]), int(coordinate[1]))
            return {"status": "ok", "detail": f"已双击 ({coordinate[0]}, {coordinate[1]})"}
        if action == "right_click":
            if not coordinate or len(coordinate) != 2:
                return {"error": "right_click 需要 coordinate=[x,y]"}
            pyautogui.rightClick(int(coordinate[0]), int(coordinate[1]))
            return {"status": "ok", "detail": f"已右击 ({coordinate[0]}, {coordinate[1]})"}
        if action == "type":
            if not text:
                return {"error": "type 需要 text"}
            pyautogui.typewrite(text, interval=0.02) if text.isascii() else pyautogui.write(text)
            return {"status": "ok", "detail": f"已输入 {len(text)} 字符"}
        if action == "key":
            if not text:
                return {"error": "key 需要 text（如 enter / ctrl+s / tab）"}
            pyautogui.hotkey(*[k.strip() for k in text.split("+")]) if "+" in text \
                else pyautogui.press(text)
            return {"status": "ok", "detail": f"已按键 {text}"}
        if action == "scroll":
            pyautogui.scroll(int(scroll_amount))
            return {"status": "ok", "detail": f"已滚动 {scroll_amount} 格（正=上 负=下）"}
        if action == "move":
            if not coordinate or len(coordinate) != 2:
                return {"error": "move 需要 coordinate=[x,y]"}
            pyautogui.moveTo(int(coordinate[0]), int(coordinate[1]), duration=duration)
            return {"status": "ok", "detail": f"已移动到 ({coordinate[0]}, {coordinate[1]})"}
        if action == "wait":
            time.sleep(min(float(duration), 10))
            return {"status": "ok", "detail": f"已等待 {duration}s"}
        return {"error": f"未知 action：{action}（见工具描述）"}
    except Exception as e:  # noqa: BLE001 —— 工具边界，错误以文本回给模型
        return {"error": f"{type(e).__name__}: {e}"}


# ---------------- 浏览器控制（Playwright，后台线程 + 独立事件循环） ----------------

_browser_lock = threading.Lock()
_loop: Any = None  # 独立事件循环里跑 playwright sync API 不行——sync API 不能在已有 loop 里起，
# 所以这里直接用 **async API + 后台事件循环**，对外暴露同步阻塞接口（跟 xwiki.py 同款思路）。


class _Browser:
    """进程内单例：事件循环 + browser 实例。页面状态（当前 tab）保留在对象里。"""

    def __init__(self) -> None:
        import asyncio

        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.pw = None
        self.browser: Any = None
        self.page: Any = None
        self.ctx: Any = None

    def _run(self, coro: Any, timeout: float = 45) -> Any:
        import asyncio

        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return fut.result(timeout=timeout)

    async def _ensure(self) -> Any:
        if self.page is not None and not self.page.is_closed():
            return self.page
        if self.pw is None:
            from playwright.async_api import async_playwright

            self.pw = await async_playwright().start()
        if self.browser is None or not self.browser.is_connected():
            # headless 是主流 agent 浏览器的默认形态（不抢用户屏幕）；viewport 对齐常见笔记本
            self.browser = await self.pw.chromium.launch(headless=True)
            self.ctx = await self.browser.new_context(
                viewport={"width": 1280, "height": 800},
                locale="zh-CN",
            )
        self.page = await self.ctx.new_page()
        return self.page

    async def _shot(self) -> bytes:
        page = await self._ensure()
        img = await page.screenshot(type="png")
        return img

    def stop(self) -> None:
        import asyncio

        async def _close():
            if self.browser:
                await self.browser.close()
            if self.pw:
                await self.pw.stop()

        try:
            self._run(_close(), timeout=15)
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)


_browser: _Browser | None = None


def browser_close() -> None:
    global _browser
    with _browser_lock:
        if _browser is not None:
            _browser.stop()
            _browser = None


def browser(action: str, url: str = "", selector: str = "", text: str = "",
            timeout: float = 30) -> dict[str, Any]:
    """浏览器控制（Playwright chromium，headless）。action 取值：
    navigate(url) / click(selector) / type(selector, text) / press(key) /
    screenshot / content（当前页正文文本）/ scroll(px) / tabs（列标签页） /
    select_tab(index) / close（关浏览器）。
    """
    global _browser
    try:
        from playwright.async_api import TimeoutError as PWTimeout

        with _browser_lock:
            if _browser is None:
                if action == "close":
                    return {"status": "ok", "detail": "浏览器本来没开"}
                _browser = _Browser()
            b = _browser

            if action == "navigate":
                if not url.strip():
                    return {"error": "navigate 需要 url"}
                page = b._run(b._ensure())

                async def _nav():
                    await page.goto(url, timeout=timeout * 1000, wait_until="domcontentloaded")

                b._run(_nav())
                title = b._run(page.title())
                return {"status": "ok", "detail": f"已打开：{title}（{page.url}）——可用 content 看正文、screenshot 看画面"}
            if action == "click":
                if not selector.strip():
                    return {"error": "click 需要 selector（CSS/XPath）"}
                page = b._run(b._ensure())
                b._run(page.click(selector, timeout=timeout * 1000))
                return {"status": "ok", "detail": f"已点击 {selector}"}
            if action == "type":
                if not selector.strip() or not text:
                    return {"error": "type 需要 selector 和 text"}
                page = b._run(b._ensure())
                b._run(page.fill(selector, text, timeout=timeout * 1000))
                return {"status": "ok", "detail": f"已在 {selector} 输入 {len(text)} 字符"}
            if action == "press":
                if not text:
                    return {"error": "press 需要 key 名（如 Enter / Tab）"}
                page = b._run(b._ensure())
                b._run(page.keyboard.press(text))
                return {"status": "ok", "detail": f"已按 {text}"}
            if action == "screenshot":
                page = b._run(b._ensure())
                data = b._run(b._shot())
                return {"status": "ok", "detail": _save_and_ocr(data, "browser.png")}
            if action == "content":
                page = b._run(b._ensure())
                body = b._run(page.inner_text("body"))
                return {"status": "ok", "detail": body[:8000] or "（页面正文为空）"}
            if action == "scroll":
                page = b._run(b._ensure())
                b._run(page.mouse.wheel(0, float(text or 600)))
                return {"status": "ok", "detail": f"已滚动 {text or 600}px"}
            if action == "tabs":
                pages = b.ctx.pages if b.ctx else []
                return {"status": "ok", "detail": "\n".join(f"{i}: {p.url}" for i, p in enumerate(pages)) or "（无标签页）"}
            if action == "select_tab":
                pages = b.ctx.pages if b.ctx else []
                idx = int(text or 0)
                if not pages or idx >= len(pages):
                    return {"error": f"标签页不存在（共 {len(pages)} 个）"}
                b.page = pages[idx]
                return {"status": "ok", "detail": f"已切换到标签页 {idx}: {pages[idx].url}"}
            if action == "close":
                browser_close()
                return {"status": "ok", "detail": "浏览器已关闭"}
            return {"error": f"未知 action：{action}（见工具描述）"}
    except PWTimeout:
        return {"error": f"超时（{timeout}s）：页面加载或元素等待未完成"}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}
