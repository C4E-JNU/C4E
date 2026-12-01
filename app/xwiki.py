"""XWiki REST 客户端 + 智能体工具（搬自老项目 C4EAI 的 xwiki_tools.py）。

来源判定（2026-12-01）：老项目这份 531 行的客户端里全是踩坑实测——
  1. 用户名大小写敏感（HaiqiangXie，小写 q）；
  2. /rest/wikis/xwiki/search 走 Solr 索引，本实例索引为空恒返回空，
     检索一律走 /query（XWQL 直查 MySQL）；
  3. 中文空间名必须 URL 编码，且返回值里转义反斜杠是字面点；
  4. XWQL 只有 LIKE 子串匹配：中文长句整句查 = 0 命中，
     必须拆词 / 相邻 2-gram 做 OR 召回，再抓正文本地打分。
重写必然丢这些经验，所以整文件搬运，只把 async httpx 改成 sync
（本项目工具链路是同步的），配置从环境常量改为 settings_store。
"""

import base64
import json
import re
import threading
import time
from urllib.parse import quote

import httpx

from . import settings_store

_client: httpx.Client | None = None
_client_lock = threading.Lock()


def _conf() -> dict[str, str]:
    v = settings_store.values()
    return {
        "base": str(v.get("xwiki.baseUrl") or "").rstrip("/"),
        "user": str(v.get("xwiki.user") or ""),
        "password": str(v.get("xwiki.password") or ""),
        "wiki": str(v.get("xwiki.wiki") or "xwiki"),
    }


def _import_env_password() -> None:
    """密码留空时回退环境变量 XWIKI_PASS（老项目形态），写进本地设置省得每次读环境。"""
    import os

    c = _conf()
    if c["base"] and c["user"] and not c["password"]:
        env = os.environ.get("XWIKI_PASS", "")
        if env:
            settings_store.update({"xwiki.password": env})


def available() -> bool:
    _import_env_password()
    c = _conf()
    return bool(c["base"] and c["user"] and c["password"])


def _headers() -> dict:
    c = _conf()
    cred = f"{c['user']}:{c['password']}"
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": "Basic " + base64.b64encode(cred.encode()).decode(),
        "User-Agent": "fastWork-XWiki-Client/1.0",
    }


def _client_get() -> httpx.Client:
    global _client
    with _client_lock:
        if _client is None:
            _client = httpx.Client(timeout=30.0)
        return _client


def _request(method: str, path: str, params: dict | None = None, **kwargs) -> dict:
    """统一发请求 + 处理响应（老项目错误分型保留）。"""
    c = _conf()
    if not c["base"]:
        return {"error": "未配置 XWiki 地址（设置 → XWiki）"}
    url = f"{c['base']}/rest{path}"
    try:
        resp = _client_get().request(method, url, headers=_headers(), params=params, **kwargs)
    except Exception as e:
        return {"error": f"XWiki 连接失败: {type(e).__name__}: {e}"}

    if resp.status_code == 401:
        return {"error": "XWiki 认证失败：请检查设置里的用户名 / 密码"}
    if resp.status_code == 403:
        return {"error": "XWiki 权限不足：该账号无权执行此操作"}
    if resp.status_code == 404:
        return {"error": f"XWiki 资源不存在: {path}"}
    if not resp.is_success:
        return {"error": f"XWiki HTTP {resp.status_code}: {resp.text[:300]}"}
    if resp.status_code == 204 or not resp.content:
        return {"success": True}
    try:
        return resp.json()
    except Exception:
        return {"raw": resp.text[:2000]}


# ── 空间层级解析（老项目实测：返回值里 ``06\. 实验仪器`` 的反斜杠
#    转义的是**字面点**，没转义的点是**层级分隔**）─────────────────
_spaces_cache = {"t": 0.0, "names": set()}


def _seg(s: str) -> str:
    """路径段编码（中文空间名/页面名必需）。统一去掉转义反斜杠。"""
    return quote(str(s).replace("\\", ""), safe="")


def _space_names() -> set:
    if _spaces_cache["names"] and (time.time() - _spaces_cache["t"] < 300):
        return _spaces_cache["names"]
    c = _conf()
    r = _request("GET", f"/wikis/{c['wiki']}/spaces", params={"number": 500})
    names = set()
    for s in (r.get("spaces") or []):
        nm = str(s.get("name", ""))
        names.add(nm)
        names.add(nm.replace("\\", ""))
    if names:
        _spaces_cache["t"] = time.time()
        _spaces_cache["names"] = names
    return names


def _greedy_space_split(plain: str, names: set):
    """把 ``06. 实验仪器与化学药品.01.南区实验室仪器清单`` 拆回已存在的层级空间。

    空间名自己就带点（``02. 新成员须知``），不能按点硬切；从长到短匹配已知空间名。
    """
    segs, rest = [], plain
    while rest:
        best = ""
        for i in range(len(rest), 0, -1):
            cand = rest[:i]
            if cand in names and (i == len(rest) or rest[i] == "."):
                best = cand
                break
        if not best:
            return None
        segs.append(best)
        rest = rest[len(best):].lstrip(".")
    return segs or None


def _space_segments(space: str) -> list:
    raw = str(space)
    plain = raw.replace("\\", "")
    names = _space_names()
    if raw in names or plain in names:
        return [plain]
    parts = re.split(r"(?<!\\)\.", raw) if "\\." in raw else raw.split(".")
    parts = [p.replace("\\", "").strip() for p in parts if p.strip()]
    if len(parts) > 1 and all(p in names for p in parts):
        return parts
    greedy = _greedy_space_split(plain, names)
    if greedy:
        return greedy
    return [plain]


def _space_path(space: str) -> str:
    segs = _space_segments(space)
    return "".join(f"/spaces/{_seg(s)}" for s in segs)


def _page_path(space: str, page_name: str) -> str:
    c = _conf()
    return f"/wikis/{c['wiki']}{_space_path(space)}/pages/{_seg(page_name)}"


def _xwql_like(term: str) -> str:
    """XWQL 字符串字面量：转义单引号与反斜杠"""
    return term.replace("\\", "\\\\").replace("'", "''")


# ── 检索（XWQL LIKE + 拆词召回 + 本地打分，老项目实测经验）──
_SYS_SPACES = ("XWiki", "WikiManager", "PanelsCode", "ColorThemes", "Sandbox")

_SPLIT_RE = re.compile(r"[\s,，。．、;；:：!！?？\"'“”‘’()（）\[\]【】《》<>]+")

# 疑问/口语填充词：不剔除的话，"怎么申请仪器" 会被拆出 "怎么/么申" 这类
# 与知识无关的 2-gram，既召回噪声又拉低命中覆盖率。
_FILLERS = {"怎么", "如何", "什么", "哪里", "在哪", "请问", "帮我", "我想",
            "一下", "可以", "怎样", "为什么", "是不是", "多少", "有没有", "的", "吗", "呢", "了"}


def _query_terms(query: str) -> list:
    """把用户/模型的一句话拆成可 OR 的词（中文长串用 2-gram）。"""
    q = (query or "").strip()
    if not q:
        return []
    parts = [p for p in _SPLIT_RE.split(q) if p and p not in _FILLERS]
    if not parts:
        return []
    if len(parts) > 1:
        return parts[:6]
    s = parts[0]
    if len(s) <= 2:
        return [s]
    grams = [s[i:i + 2] for i in range(len(s) - 1)]
    grams = [g for g in grams if g not in _FILLERS]
    return ([s] + grams)[:9]


def _where(terms: list, scope: str = "all") -> str:
    parts = []
    for t in terms:
        lit = _xwql_like(t)
        if scope == "title":
            parts.append(f"doc.title like '%{lit}%'")
        elif scope == "content":
            parts.append(f"doc.content like '%{lit}%'")
        else:
            parts.append(f"(doc.title like '%{lit}%' or doc.content like '%{lit}%')")
    return " or ".join(parts)


def _plain(s: str) -> str:
    """粗略去掉 XWiki 语法，只留可读正文（片段用）。"""
    s = re.sub(r"\{\{/?[^{}]*\}\}", " ", s)
    s = re.sub(r"\(\%.*?\%\)", " ", s)
    s = s.replace("[[", " ").replace("]]", " ")
    s = re.sub(r">>https?://\S+", " ", s)
    s = re.sub(r"https?://\S+", " ", s)
    s = re.sub(r"[=*#]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _score(content: str, title: str, terms: list) -> int:
    """正文/标题命中词数打分：标题权重高，正文按出现次数计。"""
    c = (content or "").lower()
    tl = (title or "").lower()
    score = 0
    for t in terms:
        t = t.lower()
        if not t:
            continue
        if t in tl:
            score += 6
        cnt = c.count(t)
        if cnt:
            score += min(cnt, 10)
    return score


def _snippet(content: str, terms: list, width: int = 160) -> str:
    plain = _plain(content or "")
    low = plain.lower()
    pos = -1
    for t in terms:
        p = low.find(t.lower())
        if p >= 0 and (pos < 0 or p < pos):
            pos = p
    if pos < 0:
        return plain[:width]
    start = max(0, pos - width // 3)
    return plain[start:start + width]


def search_wiki(query: str, limit: int = 10, scope: str = "all", space: str = "") -> dict:
    """按关键词检索标题/正文。scope: all | title | content；space 可按空间过滤。"""
    c = _conf()
    terms = _query_terms(query)
    if not terms:
        return {"error": "query 不能为空"}
    where = _where(terms, scope)
    if space:
        where = f"({where}) and doc.space like '%{_xwql_like(space)}%'"
    r = _request("GET", f"/wikis/{c['wiki']}/query",
                 params={"q": f"where {where}", "type": "xwql",
                         "number": min(max(limit * 4, 20), 60)})
    if "error" in r or "searchResults" not in r:
        return r
    cands = []
    for x in r.get("searchResults") or []:
        sp = str(x.get("space", "")).replace("\\", "")
        if sp.split(".")[0].strip() in _SYS_SPACES:  # 系统空间（翻译/面板）不是知识
            continue
        cands.append({"space": sp, "page": x.get("pageName", ""),
                      "title": x.get("title", ""), "version": x.get("version", ""),
                      "modified": x.get("modified", 0),
                      "full": str(x.get("pageFullName", "")).replace("\\", "")})
    if not cands:
        return {"terms": terms, "candidates": 0, "results": []}

    # 抓候选正文：既用于打分排序，也用于给出命中片段（模型据此判断"是不是我要的"）
    probe = cands[:max(limit * 2, 8)]
    for cand in probe:
        p = get_page(cand["space"], cand["page"])
        cand["_content"] = p.get("content", "") if "error" not in p else ""
        cand["_title"] = (p.get("title") or cand["title"]) if "error" not in p else cand["title"]
        cand["_score"] = _score(cand["_content"], cand["_title"], terms)
        body = (cand["_content"] + " " + cand["_title"]).lower()
        cand["_cover"] = sum(1 for t in terms if t and t.lower() in body)

    # 覆盖率只用于排序与"结果可信度"标注，不做硬过滤：
    # 中文长句拆 2-gram 后，正确页面往往只命中其中一两个词，硬砍会直接查不到。
    need = max(2, int(len(terms) * 0.5)) if len(terms) >= 3 else 0

    ranked = sorted(probe, key=lambda x: (x["_cover"], x["_score"], x.get("modified") or 0),
                    reverse=True)
    results = []
    for x in ranked[:limit]:
        results.append({
            "space": x["space"], "page": x["page"], "title": x["_title"],
            "snippet": _snippet(x["_content"], terms),
            "url": f"{c['base']}/bin/view/" + x["full"].replace(".", "/"),
            "version": x["version"], "match": "strong" if (need and x["_cover"] >= need)
            else ("weak" if need else "direct"),
        })
    return {"terms": terms, "candidates": len(cands), "results": results}


# ── 页面 CRUD / 附件 ─────────────────────────────────────────
def get_page(space: str, page_name: str) -> dict:
    return _request("GET", _page_path(space, page_name))


def create_page(space: str, page_name: str, content: str,
                title: str = "", parent: str = "") -> dict:
    body = {"title": title or page_name, "content": content, "syntax": "xwiki/2.1"}
    if parent:
        body["parent"] = parent
    return _request("PUT", _page_path(space, page_name), json=body)


def update_page(space: str, page_name: str, content: str, title: str = "") -> dict:
    cur = get_page(space, page_name)
    if "error" in cur:
        return cur
    body = {"title": title or cur.get("title", page_name), "content": content,
            "syntax": "xwiki/2.1", "version": cur.get("version", "")}
    return _request("PUT", _page_path(space, page_name), json=body)


def delete_page(space: str, page_name: str) -> dict:
    r = _request("DELETE", _page_path(space, page_name))
    if "error" not in r:
        return {"success": True, "message": f"已删除 {space}.{page_name}"}
    return r


def list_pages(space: str, limit: int = 50) -> dict:
    c = _conf()
    return _request("GET", f"/wikis/{c['wiki']}{_space_path(space)}/pages",
                    params={"number": limit})


def list_spaces(limit: int = 200, name: str = "") -> dict:
    """列出空间；name 给定时按前缀过滤（XWiki 端不支持，本地过滤）。"""
    c = _conf()
    r = _request("GET", f"/wikis/{c['wiki']}/spaces", params={"number": limit})
    if name and "error" not in r:
        kw = name.lower()
        r["spaces"] = [s for s in r.get("spaces", [])
                       if kw in str(s.get("name", "")).lower()]
    return r


def upload_attachment(space: str, page_name: str, file_path: str,
                      filename: str = "") -> dict:
    fname = filename or file_path.replace("\\", "/").rsplit("/", 1)[-1]
    with open(file_path, "rb") as f:
        data = f.read()
    return _request("PUT", f"{_page_path(space, page_name)}/attachments/{_seg(fname)}",
                    content=data, headers={"Content-Type": "application/octet-stream"})


def list_attachments(space: str, page_name: str) -> dict:
    return _request("GET", f"{_page_path(space, page_name)}/attachments")


# ── 面向大模型的工具（统一入口 read / write，action 分发——老项目定型）──
import os  # noqa: E402

from langchain_core.tools import tool  # noqa: E402

_READ_ACTIONS = ("search", "get", "list_spaces", "list_pages", "list_attachments")
_WRITE_ACTIONS = ("create", "update", "delete", "upload_attachment")


def _dumps(r: dict) -> str:
    return json.dumps(r, ensure_ascii=False, indent=2)


def _guard() -> str | None:
    if not available():
        return _dumps({"error": "XWiki 未启用：请在 设置 → XWiki 填地址、用户名与密码"
                                "（或设环境变量 XWIKI_PASS）"})
    return None


@tool
def wiki_read(action: str = "search", query: str = "", space: str = "",
              page: str = "", limit: int = 10, scope: str = "all",
              name: str = "") -> str:
    """Read from the lab XWiki. Actions: search(query) / get(space, page) /
    list_spaces(name?) / list_pages(space) / list_attachments(space, page).
    Use for lab protocols, instrument booking, group knowledge; prefer search first."""
    g = _guard()
    if g:
        return g
    c = _conf()
    a = (action or "search").strip()
    if a == "search":
        if not query:
            return _dumps({"error": "action=search 需要 query"})
        r = search_wiki(query, limit, scope, space)
        if "error" not in r:
            results = r.get("results", [])
            out = {"count": len(results), "terms": r.get("terms", []), "results": results}
            if not results:
                out["hint"] = ("No match. Try shorter keywords (1-2 words), a synonym, "
                               "or list_spaces / list_pages to browse by space.")
            elif all(x.get("match") == "weak" for x in results):
                out["hint"] = ("Weak matches only — re-search with different, more "
                               "specific keywords before concluding the wiki lacks it.")
            return _dumps(out)
        return _dumps(r)
    if a == "get":
        if not space or not page:
            return _dumps({"error": "action=get 需要 space 和 page"})
        r = get_page(space, page)
        if "error" not in r:
            r = {"space": space, "page": page, "title": r.get("title", ""),
                 "content": r.get("content", ""), "version": r.get("version", ""),
                 "author": r.get("author", ""), "modified": r.get("modified", "")}
        return _dumps(r)
    if a == "list_spaces":
        r = list_spaces(limit if limit and limit > 0 else 200, name)
        if "error" not in r:
            r = {"count": len(r.get("spaces", [])),
                 "spaces": [{"space": s.get("name", ""),
                             "home": str(s.get("home", "")).replace("\\", "")}
                            for s in r.get("spaces", [])]}
        return _dumps(r)
    if a == "list_pages":
        if not space:
            return _dumps({"error": "action=list_pages 需要 space"})
        r = list_pages(space, limit if limit and limit > 0 else 50)
        if "error" not in r:
            items = [{"page": p.get("name", ""), "title": p.get("title", ""),
                      "modified": p.get("modified", "")}
                     for p in r.get("pageSummaries", [])]
            # 这个 wiki 几乎全是子空间结构：只列本空间会只有一个 WebHome，
            # 所以顺带给出直接子空间，模型可以据此继续 list_pages 往下走。
            plain = space.replace("\\", "").rstrip(".")
            children = sorted(n for n in _space_names()
                              if n.startswith(plain + ".") and "." not in n[len(plain) + 1:])
            r = {"space": space, "count": len(items), "pages": items,
                 "child_spaces": [x.replace("\\", "") for x in children]}
        return _dumps(r)
    if a == "list_attachments":
        if not space or not page:
            return _dumps({"error": "action=list_attachments 需要 space 和 page"})
        r = list_attachments(space, page)
        if "error" not in r:
            r = {"space": space, "page": page,
                 "count": len(r.get("attachments", [])),
                 "attachments": [{"name": x.get("name", ""), "size": x.get("size", 0),
                                  "url": x.get("xwikiUrl", "")}
                                 for x in r.get("attachments", [])]}
        return _dumps(r)
    return _dumps({"error": f"未知 action: {a}；可用: {', '.join(_READ_ACTIONS)}"})


@tool
def wiki_write(action: str = "", space: str = "", page: str = "", content: str = "",
               title: str = "", parent: str = "", file_path: str = "",
               filename: str = "") -> str:
    """Write to the lab XWiki. Actions: create / update (space, page, content) /
    delete (space, page) / upload_attachment (space, page, file_path).
    Confirm with the user before delete or bulk writes."""
    g = _guard()
    if g:
        return g
    a = (action or "").strip()
    if a == "create":
        if not space or not page or not content:
            return _dumps({"error": "action=create 需要 space、page、content"})
        r = create_page(space, page, content, title, parent)
        if "error" not in r:
            c = _conf()
            r = {"success": True, "space": space, "page": page,
                 "url": f"{c['base']}/bin/view/{_seg(space)}/{_seg(page)}"}
        return _dumps(r)
    if a == "update":
        if not space or not page or not content:
            return _dumps({"error": "action=update 需要 space、page、content"})
        r = update_page(space, page, content, title)
        if "error" not in r:
            r = {"success": True, "space": space, "page": page,
                 "version": r.get("version", "")}
        return _dumps(r)
    if a == "delete":
        if not space or not page:
            return _dumps({"error": "action=delete 需要 space 和 page"})
        return _dumps(delete_page(space, page))
    if a == "upload_attachment":
        if not space or not page or not file_path:
            return _dumps({"error": "action=upload_attachment 需要 space、page、file_path"})
        if not os.path.isfile(file_path):
            return _dumps({"error": f"文件不存在: {file_path}"})
        r = upload_attachment(space, page, file_path, filename)
        if "error" not in r:
            r = {"success": True, "file": filename or os.path.basename(file_path)}
        return _dumps(r)
    return _dumps({"error": f"未知 action: {a}；可用: {', '.join(_WRITE_ACTIONS)}"})


TOOLS = [wiki_read, wiki_write]

SPEC: dict[str, dict[str, str]] = {
    "wiki_read": {"label": "查实验室 Wiki", "intent": "web", "hint": "XWiki 检索"},
    "wiki_write": {"label": "写实验室 Wiki", "intent": "generic", "hint": "XWiki 写入"},
}
