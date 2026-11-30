"""技能系统：对照 dsh packages/skill 与 ZCode skillsService 的主流设计。

主流做法（两家完全同构，源码已核对）：
1. 技能 = 一个目录 + SKILL.md（YAML frontmatter：name / description 必填）；
2. 单层深度发现（不递归），作用域 = 工作区 + 用户/全局目录；
3. **元数据（只有名字和描述）注入 system prompt**，全文不占上下文；
4. 模型按需用 `skill` / `load_skill` 工具加载全文（dsh 的 tool-skill，ZCode 的
   Skill 工具，默认有 100KB 上限）。

为什么按需加载而不是全量注入：技能是"说明书"，一次任务通常只用到一两本。
全塞进 system prompt 是 Claude Code 早期踩过的坑，后来改成 metadata-first。
"""
from __future__ import annotations

import re
from pathlib import Path

from .config import settings
from .paths import workspace_root

MAX_BODY = 100_000  # 与 ZCode Skill 工具同款上限


def _roots() -> list[tuple[str, Path]]:
    """作用域：工作区（.c4e/skills，随项目走）+ 全局（data/skills，跨项目共享）。"""
    return [
        ("workspace", workspace_root() / ".c4e" / "skills"),
        ("global", Path(settings.sqlite_path).parent / "skills"),
    ]


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """极简 frontmatter 解析：--- 包住的 key: value 行。不引 YAML 库，
    技能清单里需要的只有 name / description 两个字符串字段。"""
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.DOTALL)
    if not m:
        return {}, text
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" not in line or line.strip().startswith("#"):
            continue
        k, _, v = line.partition(":")
        meta[k.strip().lower()] = v.strip().strip("'\"")
    return meta, text[m.end():]


def list_skills() -> list[dict[str, str]]:
    r"""单层发现：roots/*/SKILL.md。同名时工作区覆盖全局（近处优先，主流约定）。"""
    out: dict[str, dict[str, str]] = {}
    for scope, root in _roots():
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            f = entry / "SKILL.md" if entry.is_dir() else None
            if f is None or not f.is_file():
                continue
            try:
                meta, body = _parse_frontmatter(f.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            name = (meta.get("name") or entry.name).strip()
            out[name] = {
                "name": name,
                "description": (meta.get("description") or "").strip(),
                "scope": scope,
                "path": str(f),
                "body": body.strip()[:MAX_BODY],
            }
    return sorted(out.values(), key=lambda s: s["name"].lower())


def read_skill(name: str) -> str | None:
    for s in list_skills():
        if s["name"] == name:
            return s["body"]
    return None


# ---------------- 写入（用户自建技能） ----------------
#
# 主流核对：dsh / ZCode 的技能都是"目录 + SKILL.md"，用户可以手写文件，但两家
# 的界面都只负责展示与加载，没有新建/编辑表单。这里是用户 2026-12-01 要求的
# 特化（"删除和修改技能"）：提供表单，但落盘格式与手写完全一致——两边都改得。

SLUG_RE = re.compile(r"[^a-z0-9-]+")


def slugify(name: str) -> str:
    s = SLUG_RE.sub("-", name.strip().lower()).strip("-")
    return s or "skill"


def _root_of(scope: str) -> Path:
    for name, root in _roots():
        if name == scope:
            return root
    raise ValueError(f"未知作用域：{scope}")


def save_skill(name: str, description: str, body: str, scope: str = "global",
               previous: str | None = None) -> dict[str, str]:
    """写 <root>/<slug>/SKILL.md。改名 = 新目录 + 删旧目录。"""
    name = name.strip()
    if not name:
        raise ValueError("技能名不能为空")
    root = _root_of(scope)
    root.mkdir(parents=True, exist_ok=True)
    slug = slugify(name)
    target = root / slug / "SKILL.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    desc = " ".join(description.split())[:300]
    text = f"---\nname: {name}\ndescription: {desc}\n---\n\n{body.strip()}\n"
    target.write_text(text, encoding="utf-8")
    if previous and slugify(previous) != slug:
        old = root / slugify(previous) / "SKILL.md"
        if old.exists():
            old.unlink()
            try:
                old.parent.rmdir()
            except OSError:
                pass
    return {
        "name": name,
        "description": desc,
        "scope": scope,
        "path": str(target),
        "body": body.strip()[:MAX_BODY],
    }


def delete_skill(name: str, scope: str = "global") -> bool:
    root = _root_of(scope)
    target = root / slugify(name) / "SKILL.md"
    if not target.exists():
        return False
    target.unlink()
    try:
        target.parent.rmdir()
    except OSError:
        pass
    return True


def prompt_section() -> str:
    """给 system prompt 的技能清单：只有名字 + 一句描述（metadata-first）。"""
    skills = list_skills()
    if not skills:
        return ""
    lines = ["## 可用技能", "用 load_skill 工具按需加载全文，不要凭想象执行："]
    for s in skills:
        desc = s["description"] or "（无描述）"
        lines.append(f"- {s['name']} — {desc[:100]}")
    return "\n".join(lines)
