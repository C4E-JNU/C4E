"use client";

/**
 * 模型供应商（用户特化：多供应商可编辑）。
 *
 * 形态照主流（Cherry Studio / Chatbox / Open WebUI）：左侧供应方列表，
 * 右侧「API 域名 + API 密钥 + 模型清单」。不做"一个巨大的表单"，
 * 是因为用户切换供应商的频率远高于改地址，左列表能一眼看到哪家有密钥。
 *
 * 三个刻意的取舍：
 * 1. 密钥输入框永远从空开始，placeholder 显示掩码。留空 = 不改动。
 *    这样明文密钥不会在浏览器和后端之间反复传，也不会躺进 React state。
 * 2. 每家一个草稿（drafts），切走再切回来改动还在。主流的设置页都这么做，
 *    否则"改了一半想看别家"就会丢输入。
 * 3. 「测试连接」走服务端代理，不用浏览器直连——OpenAI 兼容网关大多不发
 *    CORS 头，前端直连测出来的失败是假失败。
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { API_URL } from "./api";
import type { ProviderItem, ProviderModel, ProviderTestResult, ProvidersState } from "./api";
import { Icon } from "./icons";

type Draft = {
  base_url: string;
  /** 空字符串 = 不修改（后端用库里那份） */
  api_key: string;
  models: ProviderModel[];
  enabled: boolean;
  /** 密钥输入框被改过：保存时才会把这个值发上去 */
  keyTouched: boolean;
  /** 显式点过"移除"：保存时发空串让后端清掉（三态里唯一的删除入口） */
  removeKey: boolean;
};

function draftOf(p: ProviderItem): Draft {
  return {
    base_url: p.base_url,
    api_key: "",
    models: p.models.map((m) => ({ ...m })),
    enabled: p.enabled,
    keyTouched: false,
    removeKey: false,
  };
}

export default function ProvidersSection({
  onToast,
  onApplied,
}: {
  onToast: (msg: string) => void;
  /** 保存/切换后通知外层：模型名变了，参数面板要重新拉一次 */
  onApplied?: () => void;
}) {
  const [data, setData] = useState<ProvidersState | null>(null);
  const [sel, setSel] = useState<string>("");
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [test, setTest] = useState<ProviderTestResult | null>(null);
  const [adding, setAdding] = useState(false);
  const [newId, setNewId] = useState("");
  const [newLabel, setNewLabel] = useState("");

  const load = useCallback(async () => {
    try {
      const r = await fetch(API_URL.providers, { cache: "no-store" });
      const d = (await r.json()) as ProvidersState;
      setData(d);
      setDrafts({});
      setSel((cur) => cur || d.active.provider || d.providers[0]?.id || "");
    } catch {
      setErr("读取供应商配置失败");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const current = useMemo(() => data?.providers.find((p) => p.id === sel), [data, sel]);
  const draft = useMemo<Draft | null>(() => {
    if (!current) return null;
    return drafts[current.id] || draftOf(current);
  }, [current, drafts]);

  function patch(p: Partial<Draft>) {
    if (!current) return;
    const base = drafts[current.id] || draftOf(current);
    setDrafts((s) => ({ ...s, [current.id]: { ...base, ...p } }));
    setTest(null);
  }

  async function save(): Promise<boolean> {
    if (!data || !current || !draft) return false;
    setBusy(true);
    setErr("");
    try {
      const providers = data.providers.map((p) => {
        const d = drafts[p.id] || draftOf(p);
        const item: Record<string, unknown> = {
          id: p.id,
          name: p.name,
          client: p.client,
          desc: p.desc,
          base_url: d.base_url,
          enabled: d.enabled,
          models: d.models,
        };
        // 三态：填了新值才发；点了移除发空串；其余情况整个字段不发（= 不改动）
        if (d.removeKey) item.api_key = "";
        else if (d.keyTouched && d.api_key) item.api_key = d.api_key;
        return item;
      });
      const r = await fetch(API_URL.providers, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ providers, active: data.active }),
      });
      const out = await r.json();
      if (!r.ok) throw new Error(out.detail || "保存失败");
      setData(out as ProvidersState);
      setDrafts({});
      onToast("已保存");
      onApplied?.();
      return true;
    } catch (e) {
      setErr((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function runTest() {
    if (!current || !draft) return;
    setBusy(true);
    setTest(null);
    try {
      const r = await fetch(API_URL.providerTest, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider: current.id,
          base_url: draft.base_url,
          // 没输入新密钥就让后端用库里那份
          api_key: draft.keyTouched ? draft.api_key : "",
        }),
      });
      setTest((await r.json()) as ProviderTestResult);
    } catch (e) {
      setTest({ ok: false, detail: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  async function useModel(model: string) {
    if (!current || !data) return;
    // 先把这家未保存的改动落盘：否则"点了模型但地址还是旧的"会让人莫名其妙
    if (drafts[current.id]) {
      const ok = await save();
      if (!ok) return;
    }
    try {
      const r = await fetch(API_URL.providerActive, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: current.id, model }),
      });
      const out = await r.json();
      if (!r.ok) throw new Error(out.detail || "切换失败");
      setData(out as ProvidersState);
      onToast(`已切换到 ${model}`);
      onApplied?.();
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  function addModel() {
    const id = newId.trim();
    if (!id || !draft) return;
    if (draft.models.some((m) => m.id === id)) {
      setErr(`已经有 ${id} 了`);
      return;
    }
    patch({ models: [...draft.models, { id, label: (newLabel.trim() || id).slice(0, 160) }] });
    setNewId("");
    setNewLabel("");
    setAdding(false);
  }

  if (!data || !current || !draft) {
    return <div className="pv-empty">{err || "读取供应商配置…"}</div>;
  }

  const isActiveProvider = data.active.provider === current.id;
  const dirty = Boolean(drafts[current.id]);

  return (
    <div className="pv-wrap">
      {/* 左：供应方列表 */}
      <aside className="pv-list">
        {data.providers.map((p) => {
          const d = drafts[p.id];
          const hasKey = d?.keyTouched ? Boolean(d.api_key) : p.has_key;
          return (
            <button
              key={p.id}
              className={`pv-item${p.id === sel ? " on" : ""}`}
              onClick={() => { setSel(p.id); setTest(null); setErr(""); }}
              title={p.desc}
            >
              <i className="pv-dot" data-ready={hasKey} />
              <span className="pv-item-name">{p.name}</span>
              {data.active.provider === p.id && <em>使用中</em>}
            </button>
          );
        })}
        <p className="pv-tip">地址与密钥只存在本机 <code>data/providers.json</code></p>
      </aside>

      {/* 右：当前供应商配置 */}
      <div className="pv-panel">
        <div className="pv-head">
          <b>{current.name}</b>
          {isActiveProvider && <span className="zc-badge ok">使用中</span>}
          {!current.has_key && !draft.keyTouched && <span className="zc-badge">未配置密钥</span>}
          {draft.removeKey && <span className="zc-badge">保存后清除密钥</span>}
        </div>
        {current.desc && <p className="pv-desc">{current.desc}</p>}

        <div className="pv-fields">
          <div className="pv-field">
            <span>
              API 域名<small>base URL，通常以 /v1 结尾</small>
            </span>
            <input
              value={draft.base_url}
              placeholder="https://api.example.com/v1"
              onChange={(e) => patch({ base_url: e.target.value })}
              spellCheck={false}
              aria-label="API 域名"
            />
          </div>
          <div className="pv-field">
            <span>
              API 密钥<small>留空表示不改动已保存的密钥</small>
              {/* 删除入口只能是显式的：空输入框保存不等于清空（那会误伤） */}
              {(current.has_key || draft.api_key) && !draft.removeKey && (
                <button
                  type="button"
                  className="pv-clear"
                  onClick={() => patch({ api_key: "", keyTouched: true, removeKey: true })}
                  title="保存后清掉已存的密钥"
                >
                  移除
                </button>
              )}
            </span>
            <input
              type="password"
              value={draft.api_key}
              placeholder={draft.removeKey ? "保存后清除" : current.has_key ? current.key_masked : "sk-…"}
              onChange={(e) => patch({ api_key: e.target.value, keyTouched: true, removeKey: false })}
              spellCheck={false}
              autoComplete="off"
              aria-label="API 密钥"
            />
          </div>
        </div>

        <div className="pv-actions">
          <button className="zc-btn" onClick={runTest} disabled={busy}>
            {busy ? "测试中…" : "测试连接"}
          </button>
          <button className="zc-btn primary" onClick={() => void save()} disabled={busy || !dirty}>
            {dirty ? "保存" : "已保存"}
          </button>
          <span className="ag-hint">
            {current.client === "deepseek" ? "DeepSeek 官方通道" : "OpenAI 兼容协议"}
          </span>
        </div>
        {test && (
          <div className={`pv-test${test.ok ? " ok" : " bad"}`}>
            <span>{test.detail}</span>
            {test.ok && (test.models?.length || 0) > 0 && (
              <button
                className="zc-btn"
                onClick={() => {
                  const have = new Set(draft.models.map((m) => m.id));
                  const add = (test.models || []).filter((m) => !have.has(m)).slice(0, 40);
                  if (!add.length) {
                    onToast("清单里已经都有这些模型了");
                    return;
                  }
                  patch({ models: [...draft.models, ...add.map((m) => ({ id: m, label: m }))] });
                  onToast(`已加入 ${add.length} 个模型，记得保存`);
                }}
              >
                导入可用模型
              </button>
            )}
          </div>
        )}
        {err && <div className="pv-test bad">{err}</div>}

        <div className="pv-sub">可选模型</div>
        <div className="pv-models">
          {draft.models.map((m) => {
            const on = isActiveProvider && data.active.model === m.id;
            return (
              <div className={`pv-card${on ? " on" : ""}`} key={m.id}>
                <button
                  className="pv-card-main"
                  onClick={() => void useModel(m.id)}
                  title={on ? "当前正在使用" : "点击切换到该模型"}
                >
                  <b>{m.label}</b>
                  <code>{m.id}</code>
                  {on && <span className="pv-using">使用中</span>}
                </button>
                <button
                  className="pv-card-x"
                  title="从清单里移除（不影响供应商侧）"
                  onClick={() => patch({ models: draft.models.filter((x) => x.id !== m.id) })}
                >
                  <Icon name="close" size={11} />
                </button>
              </div>
            );
          })}

          {adding ? (
            <div className="pv-new">
              <input
                autoFocus
                value={newId}
                placeholder="模型 id，例如 qwen-max"
                onChange={(e) => setNewId(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") addModel();
                  if (e.key === "Escape") setAdding(false);
                }}
                spellCheck={false}
              />
              <input
                value={newLabel}
                placeholder="显示名（可留空）"
                onChange={(e) => setNewLabel(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") addModel();
                  if (e.key === "Escape") setAdding(false);
                }}
              />
              <div className="pv-new-actions">
                <button className="zc-btn primary" onClick={addModel}>添加</button>
                <button className="zc-btn" onClick={() => setAdding(false)}>取消</button>
              </div>
            </div>
          ) : (
            <button className="pv-add" onClick={() => setAdding(true)}>
              <span>＋</span>
              添加模型
            </button>
          )}
        </div>

        <div className="pv-foot">
          <button
            className={`ag-switch${draft.enabled ? " on" : ""}`}
            onClick={() => patch({ enabled: !draft.enabled })}
            aria-label="在模型列表里显示"
            title="关掉后这个供应商的模型不出现在底部模型选择器里"
          >
            <span className="ag-knob" />
          </button>
          <span>在底部的模型选择器里显示这家</span>
        </div>
      </div>
    </div>
  );
}
