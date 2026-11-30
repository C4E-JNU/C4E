"use client";

/**
 * 自动化（定时任务）—— 对齐 ZCode 的自动化面板语义：
 * 一条自动化 = 名称 + 提示词 + 触发规则；触发后**新建一个任务**跑一轮 Agent，
 * 结果就在侧栏里，过程、工具调用、结论都能回看。
 *
 * 规则只做三种（每天 HH:MM / 每小时 / 每 N 分钟），覆盖 90% 的个人自动化需求；
 * 复杂 cron 等有真实需求再加，不先堆用不上的能力。
 */

import { useCallback, useEffect, useState } from "react";
import { API_URL } from "./api";
import { Icon } from "./icons";

type Kind = "daily" | "hourly" | "interval";

type Automation = {
  id: string;
  name: string;
  prompt: string;
  kind: Kind;
  at: string | null;
  everyMinutes: number | null;
  enabled: boolean;
  lastRun: number | null;
  lastStatus: string | null;
  nextRun: number;
};

type Draft = {
  id?: string;
  name: string;
  prompt: string;
  kind: Kind;
  at: string;
  everyMinutes: number;
};

const BLANK: Draft = { name: "", prompt: "", kind: "daily", at: "09:00", everyMinutes: 30 };

function scheduleText(a: Pick<Automation, "kind" | "at" | "everyMinutes">): string {
  if (a.kind === "hourly") return "每小时";
  if (a.kind === "interval") return `每 ${a.everyMinutes || 30} 分钟`;
  return `每天 ${a.at || "09:00"}`;
}

function when(ts: number | null): string {
  if (!ts) return "从未";
  const d = new Date(ts);
  const now = Date.now();
  const diff = ts - now;
  if (diff > 0) {
    const m = Math.round(diff / 60000);
    if (m < 60) return `${m} 分钟后`;
    if (m < 1440) return `${Math.round(m / 60)} 小时后`;
    return d.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  }
  const m = Math.round(-diff / 60000);
  if (m < 1) return "刚刚";
  if (m < 60) return `${m} 分钟前`;
  if (m < 1440) return `${Math.round(m / 60)} 小时前`;
  return d.toLocaleDateString("zh-CN");
}

type Props = {
  open: boolean;
  onClose: () => void;
  onToast: (msg: string) => void;
  onRan: () => void;
};

export default function AutomationPage({ open, onClose, onToast, onRan }: Props) {
  const [items, setItems] = useState<Automation[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await fetch(API_URL.automations, { cache: "no-store" });
      const d = (await r.json()) as { automations: Automation[] };
      setItems(d.automations || []);
    } catch {
      setItems([]);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    void load();
    const t = window.setInterval(() => { void load(); }, 15000);
    return () => window.clearInterval(t);
  }, [open, load]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (draft) setDraft(null);
        else onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, draft, onClose]);

  async function save() {
    if (!draft) return;
    if (!draft.prompt.trim()) { onToast("请填写提示词"); return; }
    setBusy(true);
    try {
      const body = {
        name: draft.name.trim() || draft.prompt.trim().slice(0, 16),
        prompt: draft.prompt.trim(),
        kind: draft.kind,
        at: draft.at,
        everyMinutes: draft.everyMinutes,
      };
      const res = await fetch(draft.id ? `${API_URL.automations}/${draft.id}` : API_URL.automations, {
        method: draft.id ? "PATCH" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error(await res.text());
      setDraft(null);
      await load();
      onToast(draft.id ? "自动化已更新" : "自动化已创建");
    } catch (e) {
      onToast(`保存失败：${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  async function toggle(a: Automation) {
    await fetch(`${API_URL.automations}/${a.id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: !a.enabled }),
    });
    await load();
  }

  async function remove(a: Automation) {
    await fetch(`${API_URL.automations}/${a.id}`, { method: "DELETE" });
    await load();
    onToast("已删除");
  }

  async function runNow(a: Automation) {
    await fetch(`${API_URL.automations}/${a.id}/run`, { method: "POST" });
    onToast("已开始运行，完成后会在任务列表出现");
    window.setTimeout(() => { void load(); onRan(); }, 2500);
  }

  if (!open) return null;

  return (
    <div className="auto-page">
      <header className="auto-head">
        <div>
          <h1>自动化</h1>
          <p>按时间自动跑一轮任务；每次运行会新建一个任务，过程和结论都能回看</p>
        </div>
        <div className="auto-head-actions">
          <button className="auto-btn ghost" onClick={onClose}>关闭</button>
          <button className="auto-btn primary" onClick={() => setDraft({ ...BLANK })}>新建自动化</button>
        </div>
      </header>

      <div className="auto-body">
        {items.length === 0 ? (
          <div className="auto-empty">
            <div className="auto-empty-mark"><Icon name="sparkle" size={34} strokeWidth={1.3} /></div>
            <h2>还没有自动化</h2>
            <p>比如「每天早上 9 点，汇总工作区里昨天改动过的文件」</p>
            <button className="auto-btn primary" onClick={() => setDraft({ ...BLANK })}>创建第一个</button>
          </div>
        ) : (
          items.map((a) => (
            <article key={a.id} className={`auto-card${a.enabled ? "" : " off"}`}>
              <div className="auto-card-main">
                <div className="auto-card-title">
                  <h2>{a.name}</h2>
                  <span className="auto-chip">{scheduleText(a)}</span>
                  {!a.enabled && <span className="auto-chip off">已暂停</span>}
                </div>
                <p className="auto-prompt">{a.prompt}</p>
                <div className="auto-meta">
                  <span>下次 {when(a.nextRun)}</span>
                  <span>上次 {when(a.lastRun)}</span>
                  {a.lastStatus && a.lastStatus !== "ok" && (
                    <span className="auto-err" title={a.lastStatus}>运行异常</span>
                  )}
                </div>
              </div>
              <div className="auto-card-ops">
                <button
                  className={`auto-switch${a.enabled ? " on" : ""}`}
                  onClick={() => toggle(a)}
                  title={a.enabled ? "暂停" : "启用"}
                ><span /></button>
                <button className="auto-btn ghost" onClick={() => runNow(a)}>立即运行</button>
                <button
                  className="auto-btn ghost"
                  onClick={() => setDraft({
                    id: a.id, name: a.name, prompt: a.prompt, kind: a.kind,
                    at: a.at || "09:00", everyMinutes: a.everyMinutes || 30,
                  })}
                >编辑</button>
                <button className="auto-btn ghost danger" onClick={() => remove(a)}>删除</button>
              </div>
            </article>
          ))
        )}
      </div>

      {draft && (
        <div className="auto-modal-mask" onClick={() => setDraft(null)}>
          <div className="auto-modal" onClick={(e) => e.stopPropagation()}>
            <header>
              <h2>{draft.id ? "编辑自动化" : "新建自动化"}</h2>
              <button className="auto-x" onClick={() => setDraft(null)}>×</button>
            </header>

            <label className="auto-field">
              <span>名称</span>
              <input
                value={draft.name}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                placeholder="例如：每日工作区汇总"
              />
            </label>

            <label className="auto-field">
              <span>提示词</span>
              <textarea
                rows={4}
                value={draft.prompt}
                onChange={(e) => setDraft({ ...draft, prompt: e.target.value })}
                placeholder="每次触发时发给 Agent 的指令，例如：汇总工作区里最近 24 小时改动过的文件，列成清单"
              />
            </label>

            <div className="auto-row">
              <label className="auto-field">
                <span>频率</span>
                <select
                  value={draft.kind}
                  onChange={(e) => setDraft({ ...draft, kind: e.target.value as Kind })}
                >
                  <option value="daily">每天</option>
                  <option value="hourly">每小时</option>
                  <option value="interval">每隔 N 分钟</option>
                </select>
              </label>

              {draft.kind === "daily" && (
                <label className="auto-field">
                  <span>时间</span>
                  <input
                    type="time"
                    value={draft.at}
                    onChange={(e) => setDraft({ ...draft, at: e.target.value })}
                  />
                </label>
              )}

              {draft.kind === "interval" && (
                <label className="auto-field">
                  <span>间隔（分钟）</span>
                  <input
                    type="number"
                    min={1}
                    value={draft.everyMinutes}
                    onChange={(e) => setDraft({ ...draft, everyMinutes: Number(e.target.value) || 30 })}
                  />
                </label>
              )}
            </div>

            <footer>
              <button className="auto-btn ghost" onClick={() => setDraft(null)}>取消</button>
              <button className="auto-btn primary" onClick={save} disabled={busy}>
                {busy ? "保存中…" : "保存"}
              </button>
            </footer>
          </div>
        </div>
      )}
    </div>
  );
}
