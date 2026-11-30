"use client";

/**
 * 设置 · 工作流：把几步"子智能体任务"写下来，一键重跑。
 *
 * 与"让模型自己规划"的差别：规划是一次性的，每次都要重新想；工作流是写下来的，
 * 步骤固定、产出可对比。这是用户特化（dsh / ZCode 都没有用户可编排的 workflow）。
 */

import { useCallback, useEffect, useState } from "react";
import { API_URL } from "./api";
import type { Workflow, WorkflowRun } from "./api";
import { Icon } from "./icons";
import { MessageText } from "./zcode/MessageText";
import { copyText } from "./clipboard";

type Step = { name: string; prompt: string; agent: string };
type Draft = { previous?: string; name: string; description: string; steps: Step[] };

export default function WorkflowsSection({ onToast }: { onToast: (m: string) => void }) {
  const [list, setList] = useState<Workflow[] | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [agents, setAgents] = useState<string[]>(["general-purpose", "explore"]);
  const [runOf, setRunOf] = useState<{ name: string; input: string } | null>(null);
  const [result, setResult] = useState<WorkflowRun | null>(null);
  // 哪一步刚被复制：只做一个"已复制"回执，不用全局 toast 打断视线
  const [copied, setCopied] = useState<number | null>(null);
  // 运行中的秒数：多步工作流一跑几十秒，只写"运行中…"会让人以为卡死
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    if (!busy || !runOf) return;
    setElapsed(0);
    const t = window.setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => window.clearInterval(t);
  }, [busy, runOf]);

  async function copyOut(i: number, text: string) {
    // 统一 helper：http + 局域网 IP 时 navigator.clipboard 不存在，必须能降级
    if (await copyText(text)) {
      setCopied(i);
      window.setTimeout(() => setCopied((c) => (c === i ? null : c)), 1400);
    } else {
      onToast("复制失败：浏览器不允许访问剪贴板");
    }
  }

  const load = useCallback(async () => {
    try {
      const d = await fetch(API_URL.workflows, { cache: "no-store" }).then((r) => r.json());
      setList(d.workflows || []);
    } catch {
      setList([]);
    }
  }, []);

  useEffect(() => {
    void load();
    fetch(API_URL.agents(), { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { agents?: Array<{ name: string }> }) => {
        const names = (d.agents || []).map((a) => a.name);
        if (names.length) setAgents(names);
      })
      .catch(() => {});
  }, [load]);

  async function save() {
    if (!draft) return;
    setBusy(true);
    setErr("");
    try {
      const r = await fetch(API_URL.workflows, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(draft),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "保存失败");
      setDraft(null);
      await load();
      onToast(`已保存工作流「${draft.name}」`);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove(name: string) {
    if (!window.confirm(`删除工作流「${name}」？`)) return;
    await fetch(API_URL.workflow(name), { method: "DELETE" });
    await load();
    onToast("已删除");
  }

  async function run() {
    if (!runOf) return;
    setBusy(true);
    setResult(null);
    try {
      const r = await fetch(API_URL.workflowRun(runOf.name), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ input: runOf.input }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "运行失败");
      setResult(d as WorkflowRun);
    } catch (e) {
      onToast(`运行失败：${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  if (draft) {
    return (
      <div className="ag-editor">
        <div className="ag-ed-head">
          <button className="ag-back" onClick={() => setDraft(null)}>
            <Icon name="chevronRight" size={12} className="flip-x" />
            返回工作流列表
          </button>
          <span className="ag-ed-title">{draft.previous ? `编辑「${draft.previous}」` : "新建工作流"}</span>
        </div>

        <div className="ag-row2">
          <div className="ag-field">
            <label>名字</label>
            <input value={draft.name} placeholder="code-review" onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
            <small>落盘文件名：data/workflows/{draft.name || "name"}.json</small>
          </div>
          <div className="ag-field">
            <label>描述</label>
            <input value={draft.description} placeholder="读完需求 → 改代码 → 自测汇总" onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
          </div>
        </div>

        <div className="ag-field">
          <label>步骤（串行执行，每步一个子智能体）</label>
          <small>
            指令里可以用 <code>{"{{input}}"}</code> 引用运行时输入、<code>{"{{prev}}"}</code> 引用上一步的报告。
          </small>
          <div className="wf-steps">
            {draft.steps.map((s, i) => (
              <div className="wf-step" key={i}>
                <div className="wf-step-head">
                  <span className="wf-idx">{i + 1}</span>
                  <input
                    className="wf-name"
                    value={s.name}
                    placeholder="这一步叫什么"
                    onChange={(e) => {
                      const next = [...draft.steps];
                      next[i] = { ...s, name: e.target.value };
                      setDraft({ ...draft, steps: next });
                    }}
                  />
                  <select
                    value={s.agent}
                    onChange={(e) => {
                      const next = [...draft.steps];
                      next[i] = { ...s, agent: e.target.value };
                      setDraft({ ...draft, steps: next });
                    }}
                  >
                    {agents.map((a) => <option key={a} value={a}>{a}</option>)}
                  </select>
                  <button className="icon-btn" title="移除这一步" onClick={() => setDraft({ ...draft, steps: draft.steps.filter((_, j) => j !== i) })}>×</button>
                </div>
                <textarea
                  rows={3}
                  value={s.prompt}
                  placeholder="给这个子智能体的完整指令（它看不到主对话，要自包含）"
                  onChange={(e) => {
                    const next = [...draft.steps];
                    next[i] = { ...s, prompt: e.target.value };
                    setDraft({ ...draft, steps: next });
                  }}
                />
              </div>
            ))}
            <button
              className="zc-btn"
              onClick={() => setDraft({ ...draft, steps: [...draft.steps, { name: "", prompt: "", agent: "general-purpose" }] })}
            >
              ＋ 加一步
            </button>
          </div>
        </div>

        {err && <div className="ag-error">{err}</div>}

        <div className="ag-actions">
          <button className="zc-btn primary" onClick={save} disabled={busy || !draft.name || draft.steps.length === 0}>
            {busy ? "保存中…" : "保存"}
          </button>
          <button className="zc-btn" onClick={() => setDraft(null)}>取消</button>
        </div>
      </div>
    );
  }

  return (
    <div className="ag-list-wrap">
      <div className="ag-list">
        {list === null && <div className="zc-empty">读取中…</div>}
        {list?.length === 0 && (
          <div className="zc-empty">
            还没有工作流。工作流 = 几步固定的子智能体任务，适合"每次都这么干"的流程。
          </div>
        )}
        {list?.map((w) => (
          <div className="ag-row" key={w.name}>
            <span className="ag-dot c-green" />
            <div className="ag-main">
              <div className="ag-name">
                {w.name}
                <span className="ag-badge">{w.steps.length} 步</span>
              </div>
              <div className="ag-desc">{w.description || "（无描述）"}</div>
              <div className="ag-meta">
                {w.steps.map((s, i) => (
                  <span key={i}>{i > 0 ? " → " : ""}{s.name}</span>
                ))}
              </div>
            </div>
            <div className="ag-ops">
              <button className="zc-btn primary" onClick={() => { setResult(null); setRunOf({ name: w.name, input: "" }); }}>运行</button>
              <button className="zc-btn" onClick={() => setDraft({ ...w, previous: w.name })}>编辑</button>
              <button className="zc-btn danger" onClick={() => remove(w.name)}>删除</button>
            </div>
          </div>
        ))}
      </div>

      {runOf && (
        <div className="wf-run">
          <div className="wf-run-head">
            <b>运行「{runOf.name}」</b>
            <button className="icon-btn" onClick={() => { setRunOf(null); setResult(null); }} title="关闭">×</button>
          </div>
          <textarea
            rows={2}
            autoFocus
            value={runOf.input}
            placeholder="这次的输入（会替换指令里的 {{input}}），可留空"
            onChange={(e) => setRunOf({ ...runOf, input: e.target.value })}
          />
          <div className="ag-actions">
            <button className="zc-btn primary" onClick={run} disabled={busy}>
              {busy
                ? `运行中… ${elapsed}s（${list?.find((w) => w.name === runOf.name)?.steps.length ?? "?"} 步，每步一次模型调用）`
                : "开始运行"}
            </button>
            <span className="ag-hint">同步执行：跑完直接给每步的产出，不写进任何会话。</span>
          </div>
          {result && (
            <div className="wf-result">
              <div className="wf-sum">
                <span>
                  {result.steps.length} 步 · 共{" "}
                  {result.steps.reduce((a, s) => a + (s.seconds || 0), 0).toFixed(1)}s
                </span>
                <button className="zc-btn" onClick={() => setResult(null)}>清空结果</button>
              </div>
              {result.steps.map((s, i) => (
                <div className={`wf-out${s.ok ? "" : " bad"}`} key={i}>
                  <div className="wf-out-head">
                    <span className="wf-idx">{i + 1}</span>
                    <b>{s.name}</b>
                    <span className="ag-hint">{s.agent} · {s.seconds}s</span>
                    <button
                      className="zc-btn wf-copy"
                      onClick={() => void copyOut(i, s.output)}
                      title="复制这一步的产出"
                    >
                      {copied === i ? "已复制" : "复制"}
                    </button>
                  </div>
                  {/* 模型产出是 markdown：之前塞进 <pre> 会把 **粗体** 和 - 列表原样显出来 */}
                  <div className="md-view wf-md">
                    <MessageText text={s.output} />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="ag-foot">
        <button className="zc-btn primary" onClick={() => setDraft({ name: "", description: "", steps: [{ name: "收集信息", prompt: "{{input}}", agent: "explore" }] })}>
          ＋ 新建工作流
        </button>
        <span className="ag-hint">
          定义在 <code>data/workflows/*.json</code>，手改同样生效；每步跑在独立 thread，不污染主对话。
        </span>
      </div>
    </div>
  );
}
