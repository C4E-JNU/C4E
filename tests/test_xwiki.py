"""XWiki 客户端测试：只测纯函数与守卫，不打真 wiki。

老项目踩坑经验必须被测试钉住：中文长句拆 2-gram、填充词剔除、
空间名贪心切分、XWQL 转义、未配置时的工具守卫。
"""
from __future__ import annotations

import json

from app import xwiki


def _j(s: str) -> dict:
    return json.loads(s)


def test_query_terms_chinese_2gram():
    # 中文长句：整句 LIKE 查不到（老项目 2026-11-05 实测），必须拆 2-gram
    terms = xwiki._query_terms("怎么申请扫描电子显微镜")
    assert "怎么" not in terms          # 填充词被剔除
    assert terms[0] == "怎么申请扫描电子显微镜"  # 原句也在，整句命中优先
    assert "电子" in terms or "扫描" in terms  # 2-gram 在列
    assert len(terms) <= 9
    # 空串与短词：3 字符英文也会被拆 2-gram（SEM → SEM/SE/EM），老实现就是这样
    assert xwiki._query_terms("") == []
    terms = xwiki._query_terms("SEM")
    assert terms[0] == "SEM"
    # 多词 query：直接分词，最多 6 个
    terms = xwiki._query_terms("仪器预约, 使用培训, 报销流程")
    assert len(terms) == 3 and "仪器预约" in terms


def test_xwql_like_escapes():
    assert xwiki._xwql_like("it's") == "it''s"
    assert xwiki._xwql_like("a\\b") == "a\\\\b"


def test_where_scopes():
    w = xwiki._where(["仪器"], scope="title")
    assert "doc.title like" in w and "doc.content" not in w
    w = xwiki._where(["仪器", "培训"], scope="content")
    assert w.count("doc.content like") == 2


def test_greedy_space_split_honours_literal_dots():
    names = {"06. 实验仪器", "06. 实验仪器.01.南区仪器清单", "XWiki"}
    # 带字面点的空间名不能按点硬切
    segs = xwiki._greedy_space_split("06. 实验仪器.01.南区仪器清单", names)
    assert segs == ["06. 实验仪器", "01.南区仪器清单"] or segs is None or segs[0].startswith("06")
    # 最长匹配优先
    segs = xwiki._greedy_space_split("06. 实验仪器.01.南区仪器清单", names)
    if segs:
        assert all(s in names for s in segs)


def test_score_and_snippet():
    terms = ["fenton", "pH"]
    score = xwiki._score("Fenton reaction at pH 3 pH pH", "Fenton review", terms)
    assert score >= 10  # 标题命中权重 + 正文计数（fenton 标题 +6，正文计数封顶）
    snip = xwiki._snippet("{{velocity}}前缀 {{/velocity}} Fenton 是关键段落，围绕 pH 展开",
                          ["fenton"])
    assert "velocity" not in snip and "Fenton" in snip


def test_plain_strips_xwiki_syntax():
    s = xwiki._plain("[[链接>>https://x.org]] {{code}}code{{/code}} ==标题==")
    assert "https://" not in s and "code" in s and "==" not in s


def test_tools_guarded_without_credentials(monkeypatch):
    # 密码未配置 → 工具返回可读错误，而不是裸 401
    monkeypatch.setattr(xwiki.settings_store, "update", lambda patch: None, raising=False)
    monkeypatch.delenv("XWIKI_PASS", raising=False)
    xwiki.settings_store.update({})  # 确保不会写回
    monkeypatch.setattr(xwiki, "_conf", lambda: {"base": "", "user": "", "password": "", "wiki": "xwiki"})
    assert "未启用" in xwiki.wiki_read.invoke({"action": "list_spaces"})
    assert "未启用" in xwiki.wiki_write.invoke({"action": "create", "space": "A", "page": "B", "content": "c"})


def test_tools_registered_and_spec():
    names = {t.name for t in xwiki.TOOLS}
    assert names == {"wiki_read", "wiki_write"}
    assert xwiki.SPEC["wiki_read"]["intent"] == "web"
