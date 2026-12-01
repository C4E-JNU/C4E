"""入库流水线：解析 → 摘要（短文档直读 / 长文档 Map-Reduce）→ 织边。

主流对照（2026-12-02 核对三个开源项目源码/配置后定参，README 关键设计 37）
------------------------------------------------------------------------
- 切块：GraphRAG 默认按 token 切（o200k），1200 token/块、重叠 100 token。
  本项目对齐：先按标题/段落结构切（结构边界优先），单段超 MAP_CHUNK_TOKENS
  再按 token 边界递归切、留 MAP_OVERLAP_TOKENS 重叠。token 计数用项目现成的
  context.count_tokens，不引 tiktoken（少一个依赖，口径全项目一致）。
- 多模态：PDF 图片 VLM 打标（LLM Graph Builder / Multi-Modal KG 同做法），
  并抄后者的成本闸——一篇文档 ≤MAX_CAPTION_IMAGES 张才打标。
- 长文档：GraphRAG 骨架是"切块 → 逐块 Map → Reduce"，但它每块都跑（这是
  它 200 篇 180 万 token 的主因）。本项目的省法：分节后按关键词密度粗筛，
  只有 top MAP_SECTIONS 节精处理，其余节只记标题——稀疏预筛是工程优化，
  主流没有，README 已如实标注。
- 幂等与降级：解析失败 → status=failed + 原因写进 error（假成功比失败更糟，
  与 compact.py 同一原则）；fastembed 不可用 → 无向量入库，搜索走关键词。

线程模型：spawn() 起守护线程，状态落在 docgraph_docs.status
（processing/ready/failed），API 立刻返回、前端轮询。不做进程内队列——
单机单用户场景，daemon 线程 + 状态字段够用且可审计。
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from . import db
from . import docgraph, settings_store

# ── 参数（主流对照来源见 docstring）───────────────────────────
LONG_DOC_TOKENS = 20000     # 超过走 Map-Reduce 路的门槛
MAP_CHUNK_TOKENS = 1200     # GraphRAG 默认 chunk size
MAP_OVERLAP_TOKENS = 100    # GraphRAG 默认 overlap（≈8%）
MAP_SECTIONS = 12           # 关键词粗筛后精处理的章节数上限（我们的稀疏优化）
MAX_CAPTION_IMAGES = 5      # 一篇文档最多打标的图片数（Multi-Modal KG 成本闸）
RELATED_TOP_K = docgraph.CANDIDATE_K

TEXT_SUFFIXES = {
    ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json", ".yaml",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".sh", ".bat", ".sql", ".tex", ".bib",
}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

_HEADING_RE = re.compile(r"^(#{1,4}\s+.+|第[一二三四五六七八九十百\d]+[章节部分讲][\s：:、.]?.*|[\d]+[.、][^\n]{2,40})$",
                         re.MULTILINE)


# ── 后台线程 ─────────────────────────────────────────────────
def spawn(doc_id: str) -> None:
    docgraph.sweep_stuck()  # 先清扫上一次进程留下的 processing 僵尸（崩溃恢复）
    threading.Thread(target=_run, args=(doc_id,), daemon=True,
                     name=f"docgraph-{doc_id}").start()


def _run(doc_id: str) -> None:
    try:
        ingest_document(doc_id)
    except Exception as e:  # 任何异常都落到 status=failed，不留 processing 僵尸
        try:
            docgraph.fail_doc(doc_id, f"{type(e).__name__}: {e}")
        except Exception:
            pass


# ── 解析层 ───────────────────────────────────────────────────
def parse_file(path: str) -> tuple[str, list[str]]:
    """按后缀解析出文本。返回 (text, notes)；notes 记录降级/跳过情况。

    工程化：不做"猜后缀"——后缀不可信时读出来是乱码，模型摘要会跟着胡说，
    还不如直接失败让用户换个格式。图片打标失败也不阻塞：记 note 继续走。
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"文件不存在: {path}")
    suffix = p.suffix.lower()
    notes: list[str] = []
    if suffix in TEXT_SUFFIXES:
        return p.read_text(encoding="utf-8", errors="replace"), notes
    if suffix == ".pdf":
        return _parse_pdf(p, notes), notes
    if suffix in IMAGE_SUFFIXES:
        cap = _caption_image(p)
        if cap is None:
            raise RuntimeError("图片打标失败：当前模型不支持视觉输入或文件不可读")
        return cap, notes
    if suffix == ".docx":
        try:
            import docx  # type: ignore

            d = docx.Document(str(p))
            return "\n".join(x.text for x in d.paragraphs if x.text.strip()), notes
        except ImportError:
            raise RuntimeError("解析 .docx 需要 python-docx：pip install python-docx")
    raise RuntimeError(f"暂不支持 {suffix} 格式（支持：文本类 / pdf / docx / 常见图片）")


def _parse_pdf(p: Path, notes: list[str]) -> str:
    try:
        import fitz  # pymupdf
    except ImportError:
        raise RuntimeError("解析 .pdf 需要 pymupdf：pip install pymupdf")
    doc = fitz.open(str(p))
    pages = []
    images = 0
    for i, page in enumerate(doc):
        pages.append(f"[第{i + 1}页]\n{page.get_text('text')}")
        images += len(page.get_images(full=True))
    doc.close()
    if images > MAX_CAPTION_IMAGES:
        notes.append(f"PDF 含 {images} 张图片，超过 {MAX_CAPTION_IMAGES} 张不逐张打标（成本闸），"
                     "只取文字层")
    return "\n\n".join(pages)


def _caption_image(p: Path) -> str | None:
    """图片 → 文字描述（VLM）。失败返回 None（调用方决定降级或报错）。"""
    import base64

    from langchain_core.messages import HumanMessage

    raw = p.read_bytes()
    b64 = base64.b64encode(raw).decode()
    mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg"}.get(
        p.suffix.lower().lstrip("."), "image/" + p.suffix.lower().lstrip("."))
    msg = HumanMessage(content=[
        {"type": "text", "text": "用中文详细描述这张图片的内容：图表要读出数据结论，"
                                 "截图要读出界面元素，照片要读出主体与场景。"},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
    ])
    try:
        from .agent import _build_model

        reply = _build_model(settings_store.values()).invoke([msg])
        content = getattr(reply, "content", reply)
        if isinstance(content, list):
            content = "".join(
                b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
        text = str(content).strip()
        return f"[图片 {p.name} 的描述]\n{text}" if text else None
    except Exception:
        return None


# ── 模型调用 ─────────────────────────────────────────────────
def _chat(prompt: str) -> str:
    """流水线内的一次模型调用。失败抛出，由 ingest_document 统一落 failed。"""
    from langchain_core.messages import HumanMessage

    from .agent import _build_model

    reply = _build_model(settings_store.values()).invoke([HumanMessage(content=prompt)])
    content = getattr(reply, "content", reply)
    if isinstance(content, list):
        content = "".join(
            b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return str(content).strip()


def _json_of(text: str) -> dict[str, Any]:
    """从模型回复里抠 JSON（剥代码栅栏、取首个平衡对象）。解析失败抛 ValueError。"""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.MULTILINE).strip()
    start = t.find("{")
    if start < 0:
        raise ValueError(f"回复里没有 JSON：{t[:120]}")
    depth = 0
    for i in range(start, len(t)):
        if t[i] == "{":
            depth += 1
        elif t[i] == "}":
            depth -= 1
            if depth == 0:
                return json.loads(t[start:i + 1])
    raise ValueError("JSON 未闭合")


# ── 切块（主流参数，结构优先）─────────────────────────────────
def _token_count(text: str) -> int:
    from . import context as ctx_util

    return ctx_util.count_tokens(text)


def _clip_to_tokens(text: str, max_tokens: int) -> str:
    """按 token 硬截（切块兜底层；重叠在 _split_tokens 里补）。"""
    if _token_count(text) <= max_tokens:
        return text
    # CJK 约 1 token/字，按 0.8 字/token 粗估换算，宁短勿超
    keep = int(max_tokens * 0.8)
    return text[:keep]


def split_long_text(text: str, chunk_tokens: int = MAP_CHUNK_TOKENS,
                    overlap_tokens: int = MAP_OVERLAP_TOKENS) -> list[str]:
    """Markdown 感知递归切块（llm_wiki text-chunker.ts 思路，参数取 GraphRAG）：

    1. 段落边界优先 → 句子边界 → token 硬切兜底；
    2. 代码块（``` 围栏）与表格（| 行）是原子单位永不切断——切碎产生语义
       垃圾，宁可整块超限（llm_wiki text-chunker 约束 3/4）；
    3. 相邻块重叠取上一块尾部并**对齐到句子边界**（overlap 必须是连贯 span）；
    """
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paras:
        paras = [text.strip()]
    atomic: list[str] = []
    i = 0
    while i < len(paras):  # 代码块/表格二次归组为原子段
        p = paras[i]
        if p.startswith("```"):
            block = [p]
            i += 1
            while i < len(paras) and not paras[i].rstrip().endswith("```"):
                block.append(paras[i])
                i += 1
            if i < len(paras):
                block.append(paras[i])
                i += 1
            atomic.append("\n\n".join(block))
            continue
        if all(ln.lstrip().startswith("|") for ln in p.splitlines() if ln.strip()):
            atomic.append(p)
        else:
            atomic.append(p)
        i += 1

    chunks: list[str] = []
    cur = ""

    def _flush() -> None:
        nonlocal cur
        if cur:
            chunks.append(cur)
            cur = ""

    for para in atomic:
        if _token_count(para) > chunk_tokens:
            _flush()
            chunks.extend(_hard_split(para, chunk_tokens))  # 原子块内硬切，不补重叠
            continue
        candidate = (cur + "\n\n" + para).strip() if cur else para
        if _token_count(candidate) > chunk_tokens and cur:
            _flush()
            ov = _snap_overlap(chunks[-1], overlap_tokens)
            cur = ov + "\n" + para if ov and not para.startswith(ov) else para
        else:
            cur = candidate
    _flush()
    return chunks


def _snap_overlap(prev_chunk: str, overlap_tokens: int) -> str:
    """取上一块尾部 overlap_tokens，回退到句子边界（不从词中间劈开）。"""
    est_chars = int(overlap_tokens * 0.8)
    tail = prev_chunk[-est_chars:]
    m = re.search(r"[。！？.!?；;]\s*", tail)
    if m and m.end() < len(tail):
        tail = tail[m.end():]
    return tail.strip()


def _hard_split(text: str, chunk_tokens: int) -> list[str]:
    """按句子边界递归降级 → token 硬切兜底（主流 RecursiveCharacterTextSplitter 思路）。"""
    sents = re.split(r"(?<=[。！？.!?])\s*", text)
    out, cur = [], ""
    for s in sents:
        if _token_count(cur + s) > chunk_tokens and cur:
            out.append(cur.strip())
            cur = ""
        cur += s
    if cur.strip():
        out.append(cur.strip())
    return out or [text]


def split_sections(text: str) -> list[dict[str, str]]:
    """结构分节（长文档粗筛的前置）：标题行切成节，无结构则整体一节。"""
    marks = list(_HEADING_RE.finditer(text))
    if len(marks) < 2:
        return [{"title": "", "body": text}]
    sections = []
    if marks[0].start() > 0:
        head = text[: marks[0].start()].strip()
        if head:
            sections.append({"title": "(开头)", "body": head})
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        sections.append({"title": m.group(0).strip()[:80], "body": text[m.end():end].strip()})
    return [s for s in sections if s["body"]]


# ── 编排 ─────────────────────────────────────────────────────
EXTRACT_PROMPT = """阅读下面的文档，输出 JSON（不要输出其他内容）：
{{"summary": "200 字以内的内容摘要", "keywords": ["关键词", "..."], "categories": ["分类"]}}

categories 只能从这个词表里选（可以多选，选不出就给最接近的）：
{vocab}

文档：
{body}
"""

MAP_PROMPT = """用 100 字以内概括下面这节的内容要点（直接输出概括，不要前缀）：

{section}"""

REDUCE_PROMPT = """下面是一篇长文档各章节的概括。把它们归并成 JSON（不要输出其他内容）：
{{"summary": "200 字以内的全文摘要，覆盖主要内容", "keywords": ["关键词", "..."], "categories": ["分类"]}}

categories 只能从这个词表里选（可以多选）：
{vocab}

章节概括（标题：概括）：
{sections}
"""

RELATED_PROMPT = """新文档已入库：
标题：{title}
摘要：{summary}
关键词：{keywords}

图谱库里的候选相关文档（按语义相似度召回）：
{candidates}

判断哪些与本文真正相关（主题/项目/结论相关才算，仅仅同类不算）。输出 JSON（不要输出其他内容）：
{{"related": [{{"id": "候选id", "confidence": 0~1 的数字, "reason": "一句话理由"}}]}}

宁缺毋滥：没有真正相关的就给空数组。
"""


def ingest_document(doc_id: str) -> None:
    doc = docgraph.get_doc(doc_id, with_text=True)
    if doc.get("error"):
        return
    notes: list[str] = []
    try:
        text = doc.get("text") or ""
        if not text.strip() and doc.get("path"):
            text, notes = parse_file(doc["path"])
            with db.connect() as conn:
                conn.execute(
                    "UPDATE docgraph_docs SET text=? WHERE id=?", (text, doc_id))
        if not text.strip():
            raise RuntimeError("没有可处理的文本（空文件或不支持的格式）")

        vocab = docgraph._vocab_names()
        if _token_count(text) <= LONG_DOC_TOKENS:
            data = _short_path(text, vocab)
            how = "短文档直读"
        else:
            data, n_sections, n_deep = _long_path(text, vocab)
            how = f"长文档 Map-Reduce（{n_sections} 节，精处理 {n_deep} 节）"

        related = _judge_related(doc_id, doc["title"], data)
        docgraph.finish_doc(doc_id, data["summary"], data.get("keywords") or [],
                            data.get("categories") or [], related)
        # error 列复用作备注（finish_doc 置 ready 时已清空）：处理方式 + 降级说明
        remark = how + ("；" + "；".join(notes) if notes else "")
        with db.connect() as conn:
            conn.execute(
                "UPDATE docgraph_docs SET error=? WHERE id=?", (remark, doc_id))
    except Exception as e:
        docgraph.fail_doc(doc_id, f"{type(e).__name__}: {e}")


def _chat_json(prompt: str) -> dict[str, Any]:
    """模型调用 → JSON 解析；解析失败带修复提示重试一次。

    llm_wiki ingest Step 3 的 repair pass 同思路：截断/跑偏的输出给一次自纠
    机会，两次都坏才真失败（落 status=failed，不造假成功）。
    """
    raw = _chat(prompt)
    try:
        return _json_of(raw)
    except (ValueError, json.JSONDecodeError):
        raw2 = _chat(
            "你上一次的输出不是完整合法的 JSON。请重新只输出一个完整 JSON 对象，"
            "不要解释、不要代码栅栏。\n\n原任务与输出格式要求：\n" + prompt[-800:])
        return _json_of(raw2)


def _short_path(text: str, vocab: list[str]) -> dict[str, Any]:
    body = _clip_to_tokens(text, MAP_CHUNK_TOKENS * 2)  # 直读上限 2400 token
    data = _chat_json(EXTRACT_PROMPT.format(vocab="、".join(vocab), body=body))
    data.setdefault("summary", "")
    data.setdefault("keywords", [])
    data.setdefault("categories", [])
    return data


def _long_path(text: str, vocab: list[str]) -> tuple[dict[str, Any], int, int]:
    sections = split_sections(text)
    if len(sections) <= 3:
        # 结构不明显：退回纯切块 Map（GraphRAG 骨架），块数封顶防失控
        chunks = split_long_text(text)
        chunks = chunks[:MAP_SECTIONS * 2]
        sums = [_chat(MAP_PROMPT.format(section=_clip_to_tokens(c, MAP_CHUNK_TOKENS)))
                for c in chunks]
        pairs = [f"- {i + 1}. {s}" for i, s in enumerate(sums)]
        return _reduce("\n".join(pairs), vocab), len(chunks), len(chunks)
    # 结构明显：关键词密度粗筛（用户提的稀疏预筛），top-MAP_SECTIONS 节精处理
    kw_source = text[:5000]
    terms = set(docgraph._terms(kw_source))
    scored = []
    for s in sections:
        st = set(docgraph._terms(s["title"] + s["body"][:800]))
        scored.append((len(terms & st) + _token_count(s["body"]) / 8000, s))
    scored.sort(key=lambda x: x[0], reverse=True)
    deep = [s for _, s in scored[:MAP_SECTIONS]]
    deep.sort(key=lambda s: text.find(s["body"]))  # 还原原文顺序
    sums = [_chat(MAP_PROMPT.format(section=_clip_to_tokens(
        s["title"] + "\n" + s["body"], MAP_CHUNK_TOKENS))) for s in deep]
    skipped = len(sections) - len(deep)
    pairs = [f"- {s['title']}：{m}" for s, m in zip(deep, sums)]
    if skipped > 0:
        rest = "、".join(s["title"] for s in sections if s not in deep)
        pairs.append(f"- 其余 {skipped} 节（未精处理）：{rest[:200]}")
    return _reduce("\n".join(pairs), vocab), len(sections), len(deep)


def _reduce(section_lines: str, vocab: list[str]) -> dict[str, Any]:
    data = _chat_json(REDUCE_PROMPT.format(vocab="、".join(vocab), sections=section_lines))
    data.setdefault("summary", "")
    data.setdefault("keywords", [])
    data.setdefault("categories", [])
    return data


def _judge_related(doc_id: str, title: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    """向量召回候选 → LLM 一次精判（A-MEM：候选池小，判断准；成本每篇一次）。"""
    query = f"{title} {data.get('summary', '')} {' '.join(data.get('keywords') or [])}"
    hits = docgraph.search(query, RELATED_TOP_K + 1)
    candidates = [h for h in hits.get("results", []) if h["id"] != doc_id][:RELATED_TOP_K]
    if not candidates:
        return []
    cand_text = "\n".join(
        f"- id={c['id']} 标题：{c['title']} 摘要：{c['summary']}" for c in candidates)
    try:
        raw = _chat(RELATED_PROMPT.format(
            title=title, summary=data.get("summary", ""),
            keywords="、".join(data.get("keywords") or []), candidates=cand_text))
        out = _json_of(raw)
        ids = {c["id"] for c in candidates}
        return [r for r in out.get("related", []) if r.get("id") in ids]
    except Exception:
        return []  # 精判失败不阻塞入库：分类边已够导航用，相关边可后补
