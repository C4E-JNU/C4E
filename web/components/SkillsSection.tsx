"use client";

/**
 * 设置 · 技能：列表 + 新建 + 编辑 + 删除。
 *
 * 主流核对：dsh / ZCode 的技能都是"目录 + SKILL.md（frontmatter: name/description）"，
 * 用户在文件系统里手写，界面只负责展示与按需加载。这里的增删改是用户 2026-12-01
 * 要求的特化（"删除和修改技能"），但落盘格式与手写完全一致——两边都能改。
 *
 * 为什么还要表单：技能是"给模型看的说明书"，写错 frontmatter 会导致技能静默消失
 * （解析失败就没有 name）。表单至少保证 name/description 一定合法。
 */

import { useCallback, useEffect, useState } from "react";
import { API_URL } from "./api";
import type { SkillsState } from "./api";
import { Icon } from "./icons";

type Draft = {
  previous?: string;
  name: string;
  description: string;
  body: string;
  scope: string;
};

export default function SkillsSection({ onToast }: { onToast: (m: string) => void }) {
  const [state, setState] = useState<SkillsState | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const load = useCallback(async () => {
    try {
      const d = await fetch(API_URL.skills, { cache: "no-store" }).then((r) => r.json());
      setState(d as SkillsState);
    } catch {
      setState(null);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  async function openEdit(name: string, scope: string) {
    try {
      const d = await fetch(API_URL.skillOne(name, scope), { cache: "no-store" }).then((r) => r.json());
      if (!d.skill) throw new Error(d.detail || "读取失败");
      setErr("");
      setDraft({
        previous: d.skill.name,
        name: d.skill.name,
        description: d.skill.description,
        body: d.skill.body || "",
        scope: d.skill.scope,
      });
    } catch (e) {
      onToast(`读取失败：${(e as Error).message}`);
    }
  }

  async function save() {
    if (!draft) return;
    setBusy(true);
    setErr("");
    try {
      const r = await fetch(API_URL.skills, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(draft),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "保存失败");
      setDraft(null);
      await load();
      onToast(`已保存技能「${draft.name}」，下一轮对话生效`);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove(name: string, scope: string) {
    if (!window.confirm(`删除技能「${name}」？\n\n只会删掉这个目录下的 SKILL.md。`)) return;
    const q = new URLSearchParams({ name, scope });
    const r = await fetch(`${API_URL.skills}?${q}`, { method: "DELETE" });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      onToast(d.detail || "删除失败");
      return;
    }
    await load();
    onToast("已删除");
  }

  if (draft) {
    return (
      <div className="ag-editor">
        <div className="ag-ed-head">
          <button className="ag-back" onClick={() => setDraft(null)}>
            <Icon name="chevronRight" size={12} className="flip-x" />
            返回技能列表
          </button>
          <span className="ag-ed-title">{draft.previous ? `编辑「${draft.previous}」` : "新建技能"}</span>
        </div>

        <div className="ag-row2">
          <div className="ag-field">
            <label>技能名</label>
            <input
              value={draft.name}
              placeholder="pdf-report"
              onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            />
            <small>会写进 frontmatter 的 name，也是模型调用 load_skill 时用的名字。</small>
          </div>
          <div className="ag-field">
            <label>作用域</label>
            <select value={draft.scope} onChange={(e) => setDraft({ ...draft, scope: e.target.value })}>
              {(state?.scopes || []).map((s) => (
                <option key={s.id} value={s.id}>{s.label}</option>
              ))}
            </select>
            <small>
              {(state?.scopes || []).find((s) => s.id === draft.scope)?.dir || ""}
            </small>
          </div>
        </div>

        <div className="ag-field">
          <label>描述（只有这一句会进系统提示）</label>
          <input
            value={draft.description}
            placeholder="把 Markdown 报告导出成 PDF，含封面与目录"
            onChange={(e) => setDraft({ ...draft, description: e.target.value })}
          />
          <small>模型靠这句话决定要不要加载这本"说明书"，写清适用场景。</small>
        </div>

        <div className="ag-field">
          <label>正文（Markdown）</label>
          <textarea
            rows={16}
            className="sk-body"
            value={draft.body}
            placeholder={"# 用法\n\n1. 先用 files_read 读模板\n2. 运行 shell_run(\"pandoc …\")\n"}
            onChange={(e) => setDraft({ ...draft, body: e.target.value })}
          />
          <small>正文不占上下文，只在模型调用 load_skill 时整篇返回（上限 100KB）。</small>
        </div>

        {err && <div className="ag-error">{err}</div>}

        <div className="ag-actions">
          <button className="zc-btn primary" onClick={save} disabled={busy || !draft.name || !draft.description}>
            {busy ? "保存中…" : "保存"}
          </button>
          <button className="zc-btn" onClick={() => setDraft(null)}>取消</button>
        </div>
      </div>
    );
  }

  const items = state?.skills || [];
  return (
    <div className="ag-list-wrap">
      <div className="ag-list">
        {!state && <div className="zc-empty">读取中…</div>}
        {state && items.length === 0 && (
          <div className="zc-empty">
            还没有技能。技能是"说明书"：只有名字和一句描述进系统提示，模型按需加载全文。
          </div>
        )}
        {items.map((s) => (
          <div className="ag-row" key={`${s.scope}-${s.name}`}>
            <span className="ag-dot c-purple" />
            <div className="ag-main">
              <div className="ag-name">
                {s.name}
                <span className={`ag-badge ${s.scope === "workspace" ? "project" : "user"}`}>
                  {s.scope === "workspace" ? "工作区" : "全局"}
                </span>
              </div>
              <div className="ag-desc" title={s.description}>{s.description || "（无描述）"}</div>
              <div className="ag-meta">
                <span>{s.size} 字符</span>
                <span>·</span>
                <span className="ag-path" title={s.path}>{s.path}</span>
              </div>
            </div>
            <div className="ag-ops">
              <button className="zc-btn" onClick={() => openEdit(s.name, s.scope)}>编辑</button>
              <button className="zc-btn danger" onClick={() => remove(s.name, s.scope)}>删除</button>
            </div>
          </div>
        ))}
      </div>

      <div className="ag-foot">
        <button
          className="zc-btn primary"
          onClick={() => { setErr(""); setDraft({ name: "", description: "", body: "", scope: "global" }); }}
        >
          ＋ 新建技能
        </button>
        <span className="ag-hint">
          落盘是 <code>SKILL.md</code>（frontmatter + 正文），手写目录同样被识别；工作区同名覆盖全局。
        </span>
      </div>
    </div>
  );
}
