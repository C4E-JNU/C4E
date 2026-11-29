"""联网能力：web_search（带来源）+ web_fetch（带 SSRF 防护）。

主流对照
--------
- DSH 把「搜索」和「抓取」做成同一个 `ctx.web` 服务：一个 provider 选择策略、
  一套错误词汇、一份"来源"结构（{url, title, snippet, publishedAt}）。
  provider 可换（Exa / Perplexity / DeepSeek），模型看到的工具不变。
- Claude Code / Codex 的 WebSearch 同样是"返回可引用的来源列表"，而不是一段
  没有出处的摘要——用户必须能点回原文核对。
- ZCode 的 web 工具走内置浏览器，能力更强但依赖 GUI；服务端版本用 HTTP 直取。

为什么默认用 Bing RSS 而不是爬 HTML：
1. RSS 是稳定的结构化输出，不会因为页面改版就解析失败；
2. 不带 API key 也能用，适合本地优先的产品；
3. 返回的 title/link/description 正好就是"来源三件套"。
需要更强检索质量时，在设置里换成 Tavily / Exa / 自建 SearXNG 即可。

SSRF 是抓取功能的主要风险：
`web_fetch` 会解析域名并拒绝私有/环回/链路本地地址，重定向逐跳重新校验，
限制响应体大小。这不是"防住所有攻击"，而是"不让模型被诱导去读本机内网"。
"""
from __future__ import annotations

import html
import ipaddress
import re
import socket
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urlparse

import httpx

from . import settings_store

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
)
MAX_REDIRECTS = 3


class WebError(RuntimeError):
    """带 code 的联网错误：调用方可以按 code 分支，而不是猜字符串。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# ---------------- 搜索 ----------------

def search(query: str, max_results: int | None = None) -> dict[str, Any]:
    cfg = settings_store.values()
    provider = cfg["web.provider"]
    limit = int(max_results or cfg["web.maxResults"])
    limit = max(1, min(limit, 20))
    if provider == "off":
        raise WebError("WEB_DISABLED", "联网搜索已在设置里关闭")
    if not query.strip():
        raise WebError("WEB_INVALID_QUERY", "搜索词不能为空")

    if provider == "bing":
        sources = _search_bing(query, limit)
    elif provider == "searxng":
        sources = _search_searxng(query, limit, cfg["web.baseUrl"])
    elif provider == "tavily":
        sources = _search_tavily(query, limit, cfg["web.apiKey"])
    elif provider == "exa":
        sources = _search_exa(query, limit, cfg["web.apiKey"])
    else:
        raise WebError("WEB_PROVIDER_UNKNOWN", f"未知的搜索提供方：{provider}")

    truncated = len(sources) > limit
    return {
        "query": query,
        "provider": provider,
        "sources": sources[:limit],
        "truncated": truncated,
        "count": min(len(sources), limit),
    }


def _search_bing(query: str, limit: int) -> list[dict[str, Any]]:
    """Bing RSS：结构化、无 key。cn.bing.com 在国内可达。"""
    url = "https://cn.bing.com/search"
    try:
        with httpx.Client(timeout=15, headers={"User-Agent": UA}, follow_redirects=True) as client:
            resp = client.get(url, params={"q": query, "format": "rss"})
    except httpx.HTTPError as exc:
        raise WebError("WEB_PROVIDER_ERROR", f"搜索请求失败：{exc}") from exc
    if resp.status_code != 200:
        raise WebError("WEB_PROVIDER_ERROR", f"搜索返回 {resp.status_code}")
    try:
        root = ET.fromstring(resp.content)
    except ET.ParseError as exc:
        raise WebError("WEB_PROVIDER_ERROR", "搜索返回的不是合法 RSS") from exc

    out: list[dict[str, Any]] = []
    for item in root.iter("item"):
        link = (item.findtext("link") or "").strip()
        if not link.startswith("http"):
            continue
        out.append(
            {
                "title": _clean(item.findtext("title") or link),
                "url": link,
                "snippet": _clean(item.findtext("description") or "")[:400],
                "publishedAt": (item.findtext("pubDate") or "").strip() or None,
                "provider": "bing",
            }
        )
        if len(out) >= limit:
            break
    return out


def _search_searxng(query: str, limit: int, base: str) -> list[dict[str, Any]]:
    if not base:
        raise WebError("WEB_PROVIDER_CONFIGURED_MISSING", "SearXNG 需要填写实例地址")
    try:
        with httpx.Client(timeout=15, headers={"User-Agent": UA}) as client:
            resp = client.get(
                base.rstrip("/") + "/search",
                params={"q": query, "format": "json"},
            )
        data = resp.json()
    except Exception as exc:  # 网络/JSON 都可能失败，统一成 provider 错误
        raise WebError("WEB_PROVIDER_ERROR", f"SearXNG 请求失败：{exc}") from exc
    return [
        {
            "title": r.get("title") or r.get("url", ""),
            "url": r.get("url", ""),
            "snippet": (r.get("content") or "")[:400],
            "publishedAt": r.get("publishedDate"),
            "provider": "searxng",
        }
        for r in (data.get("results") or [])[:limit]
        if r.get("url")
    ]


def _search_tavily(query: str, limit: int, api_key: str) -> list[dict[str, Any]]:
    if not api_key:
        raise WebError("WEB_PROVIDER_CONFIGURED_MISSING", "Tavily 需要填写 API Key")
    try:
        with httpx.Client(timeout=25, headers={"User-Agent": UA}) as client:
            resp = client.post(
                "https://api.tavily.com/search",
                json={"api_key": api_key, "query": query, "max_results": limit, "search_depth": "basic"},
            )
        data = resp.json()
    except Exception as exc:
        raise WebError("WEB_PROVIDER_ERROR", f"Tavily 请求失败：{exc}") from exc
    if resp.status_code >= 400:
        raise WebError("WEB_PROVIDER_ERROR", f"Tavily 返回 {resp.status_code}：{str(data)[:160]}")
    return [
        {
            "title": r.get("title") or r.get("url", ""),
            "url": r.get("url", ""),
            "snippet": (r.get("content") or "")[:400],
            "publishedAt": r.get("published_date"),
            "provider": "tavily",
        }
        for r in (data.get("results") or [])[:limit]
        if r.get("url")
    ]


def _search_exa(query: str, limit: int, api_key: str) -> list[dict[str, Any]]:
    if not api_key:
        raise WebError("WEB_PROVIDER_CONFIGURED_MISSING", "Exa 需要填写 API Key")
    try:
        with httpx.Client(timeout=25, headers={"User-Agent": UA, "x-api-key": api_key}) as client:
            resp = client.post(
                "https://api.exa.ai/search",
                json={"query": query, "numResults": limit, "contents": {"text": {"maxCharacters": 400}}},
            )
        data = resp.json()
    except Exception as exc:
        raise WebError("WEB_PROVIDER_ERROR", f"Exa 请求失败：{exc}") from exc
    if resp.status_code >= 400:
        raise WebError("WEB_PROVIDER_ERROR", f"Exa 返回 {resp.status_code}：{str(data)[:160]}")
    return [
        {
            "title": r.get("title") or r.get("url", ""),
            "url": r.get("url", ""),
            "snippet": (r.get("text") or "")[:400],
            "publishedAt": r.get("publishedDate"),
            "provider": "exa",
        }
        for r in (data.get("results") or [])[:limit]
        if r.get("url")
    ]


def format_search(result: dict[str, Any]) -> str:
    """给模型看的来源清单：编号 + 标题 + URL + 摘要，便于它在回答里引用。"""
    lines = [f"搜索「{result['query']}」（{result['provider']}，{result['count']} 条来源）："]
    for i, s in enumerate(result["sources"], 1):
        when = f" · {s['publishedAt']}" if s.get("publishedAt") else ""
        lines.append(f"[{i}] {s['title']}\n    {s['url']}{when}")
        if s.get("snippet"):
            lines.append(f"    {s['snippet']}")
    if result.get("truncated"):
        lines.append(f"[结果已截断到 {len(result['sources'])} 条]")
    lines.append("引用时请保留编号与 URL；不要编造来源。")
    return "\n".join(lines)


# ---------------- 抓取 ----------------

_TAG = re.compile(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.I | re.S)
_BLOCK = re.compile(r"</?(p|div|br|li|tr|h[1-6]|section|article)[^>]*>", re.I)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_ANY_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")
_NL = re.compile(r"\n{3,}")


def fetch(url: str) -> dict[str, Any]:
    """抓取一个公开 HTTP(S) 页面，返回标题、正文（已去标签）、状态码与是否截断。"""
    cfg = settings_store.values()
    cap = int(cfg["web.fetchBytes"])
    deadline = 20.0

    current = url.strip()
    with httpx.Client(timeout=httpx.Timeout(deadline), headers={"User-Agent": UA}) as client:
        for _ in range(MAX_REDIRECTS + 1):
            _assert_public(current)
            try:
                with client.stream("GET", current, follow_redirects=False) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location")
                        if not location:
                            raise WebError("WEB_REDIRECT_BLOCKED", "重定向缺少目标地址")
                        current = str(httpx.URL(current).join(location))
                        continue
                    charset = resp.charset_encoding or "utf-8"
                    buf = bytearray()
                    truncated = False
                    for chunk in resp.iter_bytes():
                        buf.extend(chunk)
                        if len(buf) >= cap:
                            truncated = True
                            break
                    ctype = resp.headers.get("content-type", "")
                    status = resp.status_code
                    break
            except httpx.HTTPError as exc:
                raise WebError("WEB_FETCH_FAILED", f"抓取失败：{exc}") from exc
        else:
            raise WebError("WEB_REDIRECT_BLOCKED", "重定向次数过多")

    try:
        text = bytes(buf).decode(charset, errors="replace")
    except LookupError:
        text = bytes(buf).decode("utf-8", errors="replace")

    title = ""
    if "html" in ctype.lower() or text.lstrip().startswith("<"):
        m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
        if m:
            title = _clean(m.group(1))[:200]
        text = _html_to_text(text)
    else:
        text = text.strip()

    return {
        "url": current,
        "statusCode": status,
        "title": title,
        "contentType": ctype.split(";")[0].strip(),
        "text": text[:cap],
        "truncated": truncated,
        "chars": len(text),
    }


def format_fetch(result: dict[str, Any]) -> str:
    head = (
        f"抓取 {result['url']}（HTTP {result['statusCode']}，{result['contentType'] or '未知类型'}，"
        f"{result['chars']} 字符{'，已截断' if result['truncated'] else ''}）"
    )
    if result.get("title"):
        head += f"\n标题：{result['title']}"
    return f"{head}\n\n{result['text']}"


def _assert_public(url: str) -> None:
    """拒绝非 http(s)、带凭据、解析到内网/环回的地址（SSRF 的最小可行防线）。"""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise WebError("WEB_INVALID_URL", "只支持 http / https")
    if parsed.username or parsed.password:
        raise WebError("WEB_INVALID_URL", "URL 里不允许带账号密码")
    host = parsed.hostname
    if not host:
        raise WebError("WEB_INVALID_URL", "URL 缺少主机名")
    if host.lower() in ("localhost", "localhost.localdomain"):
        raise WebError("WEB_BLOCKED_URL", "不允许访问本机地址")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise WebError("WEB_INVALID_URL", f"域名解析失败：{host}") from exc
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise WebError("WEB_BLOCKED_URL", f"不允许访问内网地址（{host} → {addr}）")


def _html_to_text(raw: str) -> str:
    body = _TAG.sub(" ", raw)
    body = _COMMENT.sub(" ", body)
    body = _BLOCK.sub("\n", body)
    body = _ANY_TAG.sub("", body)
    body = html.unescape(body)
    body = _WS.sub(" ", body)
    body = "\n".join(line.strip() for line in body.splitlines())
    return _NL.sub("\n\n", body).strip()


def _clean(raw: str) -> str:
    text = _ANY_TAG.sub("", raw)
    return html.unescape(text).strip()


def describe() -> dict[str, Any]:
    cfg = settings_store.values()
    return {
        "provider": cfg["web.provider"],
        "maxResults": cfg["web.maxResults"],
        "fetchBytes": cfg["web.fetchBytes"],
        "configured": cfg["web.provider"] in ("bing", "off")
        or bool(cfg["web.apiKey"] or cfg["web.baseUrl"]),
    }
