# -*- coding: utf-8 -*-
"""computer / browser 工具的参数与分发测试（不真点鼠标、不真开浏览器）。"""
from unittest.mock import MagicMock, patch

import pytest

from app import computer as mod


@pytest.fixture(autouse=True)
def _reset_browser():
    """每个测试前后清掉全局浏览器实例：不清理会在线程/事件循环上积累
    （组合跑挂过一次的根因），生产里 browser_close() 由 close action 触发。"""
    yield
    if mod._browser is not None:
        mod.browser_close()


def test_computer_unknown_action():
    r = mod.computer("nope")
    assert "未知 action" in r["error"]


def test_computer_click_requires_coordinate():
    assert "coordinate" in mod.computer("click")["error"]
    assert "coordinate" in mod.computer("move")["error"]


def test_computer_type_requires_text():
    assert "text" in mod.computer("type")["error"]


def test_computer_wait():
    r = mod.computer("wait", duration=0.01)
    assert r["status"] == "ok"


def test_computer_click_dispatch():
    """click 分发到 pyautogui.click，坐标取整。"""
    pg = MagicMock()
    with patch("pyautogui.click", pg):
        r = mod.computer("click", coordinate=[100.7, 200.2])
    assert r["status"] == "ok"
    pg.assert_called_once_with(100, 200)


def test_computer_key_hotkey():
    """key 带 + 号走 hotkey 组合键。"""
    hk = MagicMock()
    with patch("pyautogui.hotkey", hk):
        r = mod.computer("key", text="ctrl+s")
    assert r["status"] == "ok"
    hk.assert_called_once_with("ctrl", "s")


def test_browser_unknown_action():
    r = mod.browser("nope")
    assert "未知 action" in r["error"]


def test_browser_close_when_never_opened():
    assert mod.browser("close")["status"] == "ok"


def test_browser_navigate_requires_url():
    assert "url" in mod.browser("navigate")["error"]


def test_browser_click_requires_selector():
    assert "selector" in mod.browser("click")["error"]
