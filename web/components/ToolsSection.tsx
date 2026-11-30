"use client";

/**
 * 设置 · 工具：开关 + 自定义命令行工具。
 *
 * 这是"极高自由度"的第一块（用户 2026-12-01 要求），主流里没有对应界面：
 * dsh 的 tool-registry 是 npm 包、ZCode 的工具由插件提供，都只能看不能改。
 * 所以这里的定位写清楚——**用户特化**，落盘是 `data/tools/*.json`，
 * 手改文件同样生效，界面只是让这件事不用打开编辑器。
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { API_URL } from "./api";
import type { ToolsState, CustomTool } from "./api";
import { Icon } from "./icons";

type Draft = {
  previous?: string;
  name: string;
  label: string;
  description: string;
  command: string;
  args: Array<{ name: string; description: string; required: boolean }>;
  timeout: number;
};

const EMPTY: Draft = {
  name: "",
  label: "",
  description: "",
  command: "",
  args: [],
  timeout: 60,
};

export default function ToolsSection({ onToast }: { onToast: (m: string) => void }) {
  const [state, setState] = useState<ToolsState | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [q, setQ] = useState("");

  const load = useCallback(async () => {
    try {
      const d = await fetch(API_URL.tools, { cache: "no-store" }).then((r) => r.json());
      setState(d as ToolsState);
    } catch {
      setState(null);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const off = useMemo(() => new Set(state?.disabled || []), [state]);
  const tools = state?.tools || [];

  const groups = useMemo(() => {
    const kw = q.trim().toLowerCase();
    const shown = tools.filter(
      (t) => !kw || t.name.toLowerCase().includes(kw) || (t.label || "").toLowerCase().includes(kw),
    );
    const g: Record<string, typeof shown> = { "内置": [], "MCP": [], "自定义": [] };
    for (const t of shown) {
      const k = t.name.startsWith("mcp__") ? "MCP" : t.name.startsWith("custom__") ? "自定义" : "内置";
      g[k].push(t);
    }
    return g;
  }, [tools, q]);

  async function toggle(name: string, enable: boolean) {
    const next = new Set(off);
    if (enable) next.delete(name);
    else next.add(name);
    await pushDisable(next, enable ? `已启用 ${name}` : `已关闭 ${name}，下一轮生效`);
  }

  /** 分组批量开/关：25 个工具逐个点太累，一组一起处理更接近真实用法。 */
  async function toggleGroup(names: string[], enable: boolean) {
    const next = new Set(off);
    for (const n of names) {
      if (enable) next.delete(n);
      else next.add(n);
    }
    await pushDisable(next, enable ? `已启用这 ${names.length} 个工具` : `已关闭这 ${names.length} 个工具，下一轮生效`);
  }

  async function pushDisable(next: Set<string>, okMsg: string) {
    setBusy(true);
    try {
      const r = await fetch(API_URL.toolsDisabled, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ names: [...next] }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "保存失败");
      setState((s) => (s ? { ...s, disabled: d.disabled } : s));
      // 关掉/打开工具会改变模型的工具表 → 内核下次请求时重建
      onToast(okMsg);
    } catch (e) {
      onToast(`保存失败：${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    if (!draft) return;
    setBusy(true);
    setErr("");
    try {
      const r = await fetch(API_URL.toolsCustom, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...draft, previous: draft.previous }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "保存失败");
      setDraft(null);
      await load();
      onToast(`已保存自定义工具 ${draft.name}`);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove(t: CustomTool) {
    if (!window.confirm(`删除自定义工具「${t.label || t.name}」？\n\n只会删掉定义文件：${t.path}`)) return;
    const r = await fetch(API_URL.toolCustom(t.name), { method: "DELETE" });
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
            返回工具列表
          </button>
          <span className="ag-ed-title">{draft.previous ? `编辑「${draft.previous}」` : "新建自定义工具"}</span>
        </div>

        <div className="ag-row2">
          <div className="ag-field">
            <label>工具名</label>
            <input
              value={draft.name}
              placeholder="run-tests"
              disabled={Boolean(draft.previous)}
              onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            />
            <small>模型看到的名字是 <code>custom__{draft.name || "工具名"}</code>，保存后不能改名。</small>
          </div>
          <div className="ag-field">
            <label>显示名</label>
            <input value={draft.label} placeholder="跑测试" onChange={(e) => setDraft({ ...draft, label: e.target.value })} />
            <small>只影响卡片标题。</small>
          </div>
        </div>

        <div className="ag-field">
          <label>描述（模型靠它决定什么时候用）</label>
          <input
            value={draft.description}
            placeholder="跑项目的 pytest，可选只跑某个文件"
            onChange={(e) => setDraft({ ...draft, description: e.target.value })}
          />
        </div>

        <div className="ag-field">
          <label>命令模板</label>
          <textarea
            rows={3}
            value={draft.command}
            placeholder="pytest {{target}} -q"
            onChange={(e) => setDraft({ ...draft, command: e.target.value })}
          />
          <small>
            用 <code>{"{{参数名}}"}</code> 引用下面的参数，执行时按文本替换；整条命令走和工作台
            「运行命令」同一条通道（超时、拒绝列表、审批都一致）。
          </small>
        </div>

        <div className="ag-field">
          <label>参数</label>
          <div className="ct-args">
            {draft.args.map((a, i) => (
              <div className="ct-arg" key={i}>
                <input
                  value={a.name}
                  placeholder="target"
                  onChange={(e) => {
                    const next = [...draft.args];
                    next[i] = { ...a, name: e.target.value };
                    setDraft({ ...draft, args: next });
                  }}
                />
                <input
                  value={a.description}
                  placeholder="要跑的文件或目录，留空跑全部"
                  onChange={(e) => {
                    const next = [...draft.args];
                    next[i] = { ...a, description: e.target.value };
                    setDraft({ ...draft, args: next });
                  }}
                />
                <label className="ct-req">
                  <input
                    type="checkbox"
                    checked={a.required}
                    onChange={(e) => {
                      const next = [...draft.args];
                      next[i] = { ...a, required: e.target.checked };
                      setDraft({ ...draft, args: next });
                    }}
                  />
                  必填
                </label>
                <button className="icon-btn" title="移除" onClick={() => setDraft({ ...draft, args: draft.args.filter((_, j) => j !== i) })}>
                  ×
                </button>
              </div>
            ))}
            <button
              className="zc-btn"
              onClick={() => setDraft({ ...draft, args: [...draft.args, { name: "", description: "", required: true }] })}
            >
              ＋ 加一个参数
            </button>
          </div>
        </div>

        <div className="ag-row2">
          <div className="ag-field">
            <label>超时（秒）</label>
            <input
              type="number"
              min={1}
              max={600}
              value={draft.timeout}
              onChange={(e) => setDraft({ ...draft, timeout: Number(e.target.value) || 60 })}
            />
          </div>
          <div className="ag-field">
            <label>风险</label>
            <input value="高（每次调用都要审批）" disabled />
            <small>自定义工具等于"能执行任意命令"，不能降级。</small>
          </div>
        </div>

        {err && <div className="ag-error">{err}</div>}

        <div className="ag-actions">
          <button className="zc-btn primary" onClick={save} disabled={busy || !draft.name || !draft.description || !draft.command}>
            {busy ? "保存中…" : "保存"}
          </button>
          <button className="zc-btn" onClick={() => setDraft(null)}>取消</button>
        </div>
      </div>
    );
  }

  return (
    <div className="ct-wrap">
      <div className="ct-head">
        <div className="pt-search ct-search">
          <span><Icon name="search" size={13} /></span>
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="筛选工具名" />
        </div>
        <span className="ag-hint">
          共 {tools.length} 个工具 · 已关 {off.size} 个
        </span>
      </div>

      {!state && <div className="zc-empty">读取中…</div>}

      {Object.entries(groups).map(([group, items]) =>
        items.length === 0 ? null : (
          <div className="ct-group" key={group}>
            <div className="ct-group-head">
              <b>{group}</b>
              <span>{items.length}</span>
              <button
                className="zc-btn ct-bulk"
                disabled={busy}
                title="这一组全部启用 / 全部关闭"
                onClick={() => void toggleGroup(items.map((t) => t.name), items.some((t) => off.has(t.name)))}
              >
                {items.some((t) => off.has(t.name)) ? "全开" : "全关"}
              </button>
            </div>
            {items.map((t) => {
              const on = !off.has(t.name);
              return (
                <div
                  className={`ct-row${on ? "" : " off"}`}
                  key={t.name}
                  // 整行可点：开关在右边很窄，25 行每行都要瞄准一次太累
                  onClick={() => void toggle(t.name, !on)}
                  role="switch"
                  aria-checked={on}
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      void toggle(t.name, !on);
                    }
                  }}
                >
                  <span className="ct-ico" data-intent={t.intent}>
                    <Icon name={t.intent === "mcp" ? "link" : t.intent === "terminal" ? "terminal" : "dot"} size={12} />
                  </span>
                  <div className="ct-main">
                    <div className="ct-name">
                      {t.label || t.name}
                      <code>{t.name}</code>
                      {t.risk === "2" && <span className="ct-risk">高风险</span>}
                    </div>
                    <div className="ct-desc" title={t.description}>{t.description}</div>
                  </div>
                  {t.name.startsWith("custom__") && (
                    <button
                      className="zc-btn"
                      onClick={(e) => {
                        // 行本身是开关：子按钮必须掐掉冒泡，否则点"编辑"会顺手把工具关掉
                        e.stopPropagation();
                        const c = (state?.custom || []).find((x) => `custom__${x.name}` === t.name);
                        if (!c) return;
                        setErr("");
                        setDraft({ ...c, previous: c.name });
                      }}
                    >
                      编辑
                    </button>
                  )}
                  {t.name.startsWith("custom__") && (
                    <button
                      className="zc-btn danger"
                      onClick={(e) => {
                        e.stopPropagation();
                        const c = (state?.custom || []).find((x) => `custom__${x.name}` === t.name);
                        if (c) void remove(c);
                      }}
                    >
                      删除
                    </button>
                  )}
                  <button
                    className={`ag-switch${on ? " on" : ""}`}
                    title={on ? "关闭：模型看不到这个工具" : "启用"}
                    disabled={busy}
                    onClick={(e) => {
                      e.stopPropagation();
                      void toggle(t.name, !on);
                    }}
                  >
                    <span className="ag-knob" />
                  </button>
                </div>
              );
            })}
          </div>
        ),
      )}

      <div className="ag-foot">
        <button className="zc-btn primary" onClick={() => { setErr(""); setDraft({ ...EMPTY }); }}>
          ＋ 新建自定义工具
        </button>
        <span className="ag-hint">
          定义存在 <code>data/tools/*.json</code>，手改文件同样生效；
          关掉的工具只是不进模型工具表，实现没删，随时能开回来。
        </span>
      </div>
    </div>
  );
}
