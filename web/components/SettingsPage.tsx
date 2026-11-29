"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { DEFAULT_SETTINGS, loadSettings, type Settings } from "./SettingsModal";
import { API_URL } from "./api";
import type { ContextInfo, MemoryData, MemoryLayer, ParamSpec } from "./api";
import type { GroupMeta, SessionMeta } from "./useSessions";

export type SettingsSection =
  | "general" | "appearance" | "models" | "browser" | "computer" | "remote" | "shortcuts"
  | "personalization" | "behavior" | "memory" | "context" | "permissions" | "web"
  | "subagents" | "plugins" | "mcp" | "skills" | "commands" | "hooks"
  | "index" | "usage";

type Item = { id: SettingsSection; label: string; icon: string; desc: string; group: string };

export const SETTINGS_ITEMS: Item[] = [
  { id: "general", label: "常规", icon: "⚙", desc: "语言、数据目录、更新与通知", group: "基础设置" },
  { id: "appearance", label: "界面", icon: "◐", desc: "主题、字号、消息展示", group: "基础设置" },
  { id: "models", label: "模型设置", icon: "◇", desc: "模型供应商、凭据与可用模型", group: "基础设置" },
  { id: "browser", label: "浏览器", icon: "◎", desc: "内置浏览器与数据清理", group: "基础设置" },
  { id: "computer", label: "电脑控制", icon: "▣", desc: "桌面操作权限与能力", group: "基础设置" },
  { id: "remote", label: "远程设备", icon: "⇄", desc: "SSH / WSL 远程工作区", group: "基础设置" },
  { id: "shortcuts", label: "键盘快捷键", icon: "⌘", desc: "命令与按键绑定", group: "基础设置" },

  { id: "personalization", label: "个性化", icon: "✦", desc: "助手风格与自定义指令", group: "Agent 能力" },
  { id: "behavior", label: "行为与工具", icon: "⚒", desc: "工具策略、提问与思考展示", group: "Agent 能力" },
  { id: "memory", label: "记忆", icon: "◈", desc: "全局 / 组内 / 单次对话三层记忆，可读可改", group: "Agent 能力" },
  { id: "context", label: "上下文与压缩", icon: "◫", desc: "窗口预算、压缩方式、大结果落盘", group: "Agent 能力" },
  { id: "permissions", label: "权限与沙箱", icon: "⛨", desc: "只读 / 工作区写入 / 完全访问，审批与命令拒绝列表", group: "Agent 能力" },
  { id: "web", label: "搜索与网页", icon: "⊕", desc: "搜索提供方、来源数量、抓取边界", group: "Agent 能力" },
  { id: "subagents", label: "子智能体", icon: "⧉", desc: "子智能体模型与工具权限", group: "Agent 能力" },
  { id: "plugins", label: "插件", icon: "▦", desc: "已安装插件与市场源", group: "Agent 能力" },
  { id: "mcp", label: "MCP 服务器", icon: "▤", desc: "MCP 连接与工具发现", group: "Agent 能力" },
  { id: "skills", label: "技能", icon: "✧", desc: "项目级与用户级技能", group: "Agent 能力" },
  { id: "commands", label: "命令", icon: "/", desc: "自定义 .md 命令", group: "Agent 能力" },
  { id: "hooks", label: "钩子", icon: "⌁", desc: "任务生命周期钩子", group: "Agent 能力" },

  { id: "index", label: "索引库", icon: "▥", desc: "工作区索引状态", group: "数据与统计" },
  { id: "usage", label: "使用统计", icon: "▧", desc: "请求、工具调用与额度", group: "数据与统计" },
];

type Ext = Settings & {
  showThought: boolean;
  showTodo: boolean;
  toolSearch: boolean;
  autoContinue: boolean;
  replyLang: string;
  memory: boolean;
  subagents: boolean;
  permission: "full" | "ask";
};

const EXT_KEY = "c4e.settings.v1";
const DEFAULTS: Ext = {
  ...DEFAULT_SETTINGS,
  showThought: true, showTodo: true, toolSearch: true, autoContinue: false,
  replyLang: "中文", memory: true, subagents: true,
};

function loadExt(): Ext {
  if (typeof window === "undefined") return DEFAULTS;
  try {
    const raw = localStorage.getItem(EXT_KEY);
    return raw ? { ...DEFAULTS, ...JSON.parse(raw) } : DEFAULTS;
  } catch { return DEFAULTS; }
}

type Props = {
  open: boolean;
  initial?: string;
  onClose: () => void;
  onToast: (msg: string) => void;
  status?: {
    model?: string;
    ready?: boolean;
    storage?: string;
    tools?: string[];
    usage?: Record<string, number>;
    permissions?: {
      mode: string;
      approval: string;
      presets: { mode: string; approval: string; name: string; desc: string }[];
      pending: number;
    };
    web?: { provider: string; configured: boolean; maxResults: number; fetchBytes: number };
  };
  groups?: GroupMeta[];
  sessions?: SessionMeta[];
  activeSessionId?: string | null;
};

const SCOPE_LABEL: Record<MemoryLayer["scope"], string> = {
  global: "全局记忆",
  group: "组内记忆",
  session: "单次对话",
};

/** 设置页：全屏覆盖、左侧 264px 三组导航、右侧卡片行（对齐 ZCode settings-sidebar-layout.md） */
export default function SettingsPage({
  open, initial, onClose, onToast, status, groups = [], sessions = [], activeSessionId,
}: Props) {
  const [s, setS] = useState<Ext>(DEFAULTS);
  const [section, setSection] = useState<SettingsSection>("general");
  const [q, setQ] = useState("");
  const [recent, setRecent] = useState<SettingsSection[]>([]);
  const contentRef = useRef<HTMLDivElement>(null);

  // 运行时参数（记忆/上下文/模型）：唯一真相在服务端，schema 驱动渲染
  const [schema, setSchema] = useState<ParamSpec[]>([]);
  const [params, setParams] = useState<Record<string, unknown>>({});

  // 三层记忆
  const [mem, setMem] = useState<MemoryData | null>(null);
  const [scope, setScope] = useState<MemoryLayer["scope"]>("global");
  const [gid, setGid] = useState("");
  const [sid, setSid] = useState("");
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [showPreview, setShowPreview] = useState(false);
  const [ctxInfo, setCtxInfo] = useState<ContextInfo | null>(null);
  const [testing, setTesting] = useState(false);

  useEffect(() => {
    if (!open) return;
    setS(loadExt());
    const target = (initial as SettingsSection) || "general";
    if (SETTINGS_ITEMS.some((i) => i.id === target)) setSection(target);

    // 运行参数：值和 schema 一起拿，前端不猜范围
    fetch(API_URL.settingsSchema, { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { schema?: ParamSpec[]; values?: Record<string, unknown> }) => {
        setSchema(d.schema ?? []);
        setParams(d.values ?? {});
      })
      .catch(() => {});

    // 本地缓存先渲染，再从服务端拉一次：设置属于账号级偏好，换设备也该在
    fetch(API_URL.settings, { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { settings?: Record<string, unknown> }) => {
        const remote = d.settings || {};
        if (Object.keys(remote).length === 0) return;
        const merged = { ...loadExt(), ...(remote as Partial<Ext>) };
        setS(merged);
        localStorage.setItem(EXT_KEY, JSON.stringify(merged));
        document.documentElement.setAttribute("data-theme", merged.theme);
        document.documentElement.style.setProperty("--font-scale", String(merged.fontScale));
      })
      .catch(() => {});
  }, [open, initial]);

  // 默认选中当前任务 / 它的分组：打开记忆页直接看到"我现在这段对话"的记忆
  useEffect(() => {
    if (!open) return;
    setSid((prev) => prev || activeSessionId || sessions[0]?.id || "");
    setGid((prev) => {
      if (prev) return prev;
      const g = sessions.find((x) => x.id === activeSessionId)?.groupId;
      return g || groups[0]?.id || "";
    });
  }, [open, activeSessionId, sessions, groups]);

  const loadMemory = useCallback(async () => {
    try {
      const d = await fetch(API_URL.memory(sid || undefined, gid || undefined), { cache: "no-store" })
        .then((r) => r.json());
      setMem(d as MemoryData);
    } catch {
      setMem(null);
    }
  }, [sid, gid]);

  useEffect(() => {
    // 记忆数据在「个性化」的注入顺序里也要用，所以打开设置就拉，不只记忆页
    if (open) void loadMemory();
  }, [open, loadMemory]);

  useEffect(() => {
    if (!open || section !== "context" || !sid) return;
    fetch(API_URL.context(sid), { cache: "no-store" })
      .then((r) => r.json())
      .then((d) => setCtxInfo(d as ContextInfo))
      .catch(() => setCtxInfo(null));
  }, [open, section, sid, params["ctx.budget"], params["ctx.compactAt"]]);

  // 切换层/切换分组或会话后，编辑框换成那一层的内容
  useEffect(() => {
    const l = mem?.layers?.find((x) => x.scope === scope);
    setDraft(l?.text ?? "");
  }, [mem, scope]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !q) onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, q, onClose]);

  function patch(p: Partial<Ext>) {
    const next = { ...s, ...p };
    setS(next);
    localStorage.setItem(EXT_KEY, JSON.stringify(next));
    document.documentElement.setAttribute("data-theme", next.theme);
    document.documentElement.style.setProperty("--font-scale", String(next.fontScale));
    // 双写：本地立即生效（无闪烁），服务端持久化（重装/换设备仍在）
    fetch(API_URL.settings, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ settings: next }),
    }).catch(() => {});
  }

  /** 参数改动：服务端校验 + 钳制后回传全量，界面立即显示"真实生效值" */
  async function saveParam(key: string, value: unknown) {
    setParams((p) => ({ ...p, [key]: value }));
    try {
      const d = await fetch(API_URL.settings, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ settings: { [key]: value } }),
      }).then((r) => r.json() as Promise<{ values?: Record<string, unknown> }>);
      if (d.values) setParams(d.values);
      onToast("已保存，下一轮生效");
    } catch {
      onToast("保存失败，请检查内核是否在线");
    }
  }

  /** 一次写多个参数：权限预设必须同时改 mode 与 approval，分两次写会出现中间态 */
  async function savePair(patch: Record<string, unknown>) {
    setParams((p) => ({ ...p, ...patch }));
    try {
      const d = await fetch(API_URL.settings, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ settings: patch }),
      }).then((r) => r.json() as Promise<{ values?: Record<string, unknown> }>);
      if (d.values) setParams(d.values);
      onToast("默认权限已更新");
    } catch {
      onToast("保存失败，请检查内核是否在线");
    }
  }

  async function testWeb() {
    setTesting(true);
    try {
      const r = await fetch(API_URL.webSearch("LangGraph", 3), { cache: "no-store" });
      const d = await r.json();
      if (!r.ok) {
        onToast(d?.detail?.message || "搜索不可用，请检查提供方与密钥");
      } else {
        onToast(`搜索可用：${d.provider} 返回 ${d.sources?.length ?? 0} 条来源`);
      }
    } catch {
      onToast("搜索请求失败");
    } finally {
      setTesting(false);
    }
  }

  async function saveLayer(text?: string) {
    const ref = scope === "global" ? "" : scope === "group" ? gid : sid;
    if (scope === "group" && !gid) return onToast("先在下面选一个分组");
    if (scope === "session" && !sid) return onToast("先打开或选一个任务");
    setSaving(true);
    try {
      const r = await fetch(API_URL.memorySave, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scope, ref, text: text ?? draft }),
      });
      if (!r.ok) throw new Error(String(r.status));
      await loadMemory();
      onToast("记忆已保存，下一轮对话生效");
    } catch {
      onToast("保存失败");
    } finally {
      setSaving(false);
    }
  }

  async function clearLayer() {
    const ref = scope === "global" ? "" : scope === "group" ? gid : sid;
    if (!window.confirm(`清空${SCOPE_LABEL[scope]}？内容会立即从注入块里消失。`)) return;
    await fetch(`${API_URL.memorySave}?scope=${scope}&ref=${encodeURIComponent(ref)}`, { method: "DELETE" });
    await loadMemory();
    onToast("已清空");
  }

  function go(id: SettingsSection) {
    setSection(id);
    setRecent((prev) => [id, ...prev.filter((x) => x !== id)].slice(0, 4));
    contentRef.current?.scrollTo({ top: 0 });
  }

  const filtered = useMemo(() => {
    const k = q.trim().toLowerCase();
    if (!k) return SETTINGS_ITEMS;
    return SETTINGS_ITEMS.filter((i) => (i.label + i.desc + i.group).toLowerCase().includes(k));
  }, [q]);

  const groupsBy = (name: string) => SETTINGS_ITEMS.filter((i) => i.group === name);
  const current = SETTINGS_ITEMS.find((i) => i.id === section);
  const layerOf = (sc: MemoryLayer["scope"]) => mem?.layers?.find((x) => x.scope === sc);

  if (!open) return null;

  return (
    <div className="settings-page">
      <aside className="settings-nav">
        <div className="sn-top">
          <button className="sn-back" onClick={onClose} title="返回工作区">←</button>
          <span className="sn-title">设置</span>
        </div>

        <div className="sn-search">
          <span>⌕</span>
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜索设置" />
          {q && <button onClick={() => setQ("")} title="清空">×</button>}
        </div>

        <div className="sn-scroll">
          {q ? (
            <div className="sn-results">
              {filtered.length === 0 && <div className="sn-empty">没有匹配的设置</div>}
              {filtered.map((i) => (
                <button key={i.id} className={`sn-item${i.id === section ? " on" : ""}`} onClick={() => { go(i.id); setQ(""); }}>
                  <span className="sn-ico">{i.icon}</span>
                  <span className="sn-label">{i.label}<small>{i.group}</small></span>
                </button>
              ))}
            </div>
          ) : (
            ["基础设置", "Agent 能力", "数据与统计"].map((g) => (
              <div key={g} className="sn-group">
                <div className="sn-group-title">{g}</div>
                {groupsBy(g).map((i) => (
                  <button key={i.id} className={`sn-item${i.id === section ? " on" : ""}`} onClick={() => go(i.id)}>
                    <span className="sn-ico">{i.icon}</span>
                    <span className="sn-label">{i.label}</span>
                  </button>
                ))}
              </div>
            ))
          )}
          {recent.length > 0 && !q && (
            <div className="sn-group">
              <div className="sn-group-title">最近访问</div>
              {recent.map((id) => {
                const it = SETTINGS_ITEMS.find((x) => x.id === id);
                if (!it) return null;
                return (
                  <button key={id} className="sn-item sn-recent" onClick={() => go(id)}>
                    <span className="sn-ico">{it.icon}</span><span className="sn-label">{it.label}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </aside>

      <main className="settings-content" ref={contentRef}>
        <header className="sc-head">
          <div>
            <h1>{current?.label}</h1>
            <p>{current?.desc}</p>
          </div>
          <button className="sc-close" onClick={onClose}>关闭</button>
        </header>

        <div className="sc-body">
          {section === "general" && (
            <Card title="应用">
              <Row label="界面语言" desc="界面文字与提示语言">
                <select className="zc-select" value="zh-CN" onChange={() => onToast("语言切换待接入 i18n")}>
                  <option value="zh-CN">简体中文</option>
                  <option value="en">English</option>
                </select>
              </Row>
              <Row label="数据目录" desc="会话、工作区与索引的本地存储位置">
                <code className="zc-code">{status?.storage || "sqlite://./data/agent.db"}</code>
              </Row>
              <Row label="自动更新" desc="启动时检查新版本">
                <Toggle on={false} onChange={() => onToast("开源构建默认关闭自动更新")} />
              </Row>
              <Row label="通知" desc="任务完成与需要确认时提醒">
                <Toggle on onChange={() => {}} />
              </Row>
            </Card>
          )}

          {section === "appearance" && (
            <Card title="外观">
              <Row label="主题" desc="浅色 / 深色，跟随系统或手动">
                <Segmented value={s.theme} options={[["light", "浅色"], ["dark", "深色"]]} onChange={(v) => patch({ theme: v as "light" | "dark" })} />
              </Row>
              <Row label="字体大小" desc="界面文字缩放">
                <Segmented
                  value={String(s.fontScale)}
                  options={[["0.9", "小"], ["1", "标准"], ["1.1", "大"], ["1.2", "特大"]]}
                  onChange={(v) => patch({ fontScale: Number(v) })}
                />
              </Row>
              <Row label="显示思考过程" desc="在对话中展示模型的推理内容">
                <Toggle on={s.showThought} onChange={(v) => patch({ showThought: v })} />
              </Row>
              <Row label="显示待办" desc="展示任务内的 todo 列表">
                <Toggle on={s.showTodo} onChange={(v) => patch({ showTodo: v })} />
              </Row>
            </Card>
          )}

          {section === "models" && (
            <>
              <Card title="模型供应商">
                <Row label="DeepSeek" desc="OpenAI 兼容接口 · 当前默认">
                  <span className={`zc-badge${status?.ready ? " ok" : ""}`}>{status?.ready ? "已连接" : "未配置密钥"}</span>
                </Row>
                <Row label="上下文窗口" desc="在「上下文与压缩」里可调预算；这里跟随模型默认">
                  <code className="zc-code">{String(params["ctx.budget"] ?? 64000)} tokens</code>
                </Row>
                <Row label="添加供应商" desc="OpenAI 兼容 / Anthropic 兼容">
                  <button className="zc-btn" onClick={() => onToast("供应商表单待接入")}>添加</button>
                </Row>
              </Card>
              <Card title="采样参数">
                <ParamRows items={schema.filter((i) => i.group === "model")} values={params} onChange={saveParam} />
              </Card>
            </>
          )}

          {section === "memory" && (
            <>
              <Card title="三层记忆">
                <div className="mem-tabs">
                  {(["global", "group", "session"] as MemoryLayer["scope"][]).map((sc) => (
                    <button key={sc} className={`mem-tab${scope === sc ? " on" : ""}`} onClick={() => setScope(sc)}>
                      {SCOPE_LABEL[sc]}
                      <small>{layerOf(sc)?.chars ?? 0} 字</small>
                    </button>
                  ))}
                </div>

                <div className="mem-context">
                  {scope === "global" && (
                    <span className="mem-hint">跨所有分组生效。放长期偏好与硬性规则，例如「回答用中文」「不要动 .env」。</span>
                  )}
                  {scope === "group" && (
                    <>
                      <select className="zc-select" value={gid} onChange={(e) => setGid(e.target.value)}>
                        {groups.length === 0 && <option value="">还没有分组</option>}
                        {groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
                      </select>
                      <span className="mem-hint">只在这个分组的对话里注入；文件就在分组目录里，跟着项目走。</span>
                    </>
                  )}
                  {scope === "session" && (
                    <>
                      <select className="zc-select" value={sid} onChange={(e) => setSid(e.target.value)}>
                        {sessions.length === 0 && <option value="">还没有任务</option>}
                        {sessions.map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}
                      </select>
                      <span className="mem-hint">只属于这一次对话，切换任务不会带过去。</span>
                    </>
                  )}
                </div>

                <div className="mem-meta">
                  <span>{layerOf(scope)?.chars ?? 0} 字 · {layerOf(scope)?.tokens ?? 0} tokens</span>
                  <span>上限 {layerOf(scope)?.limit ?? 0} 字{layerOf(scope)?.truncated ? " · 已截断" : ""}</span>
                  {layerOf(scope)?.path && <code className="zc-code">{layerOf(scope)?.path}</code>}
                  {scope === "session" && <code className="zc-code">存于会话库</code>}
                </div>

                <textarea
                  className="mem-editor"
                  value={draft}
                  spellCheck={false}
                  placeholder={
                    scope === "global"
                      ? "例如：\n- 回复用简体中文，代码注释也用中文\n- 改文件前先读一遍，不要凭空重写"
                      : scope === "group"
                        ? "写这个项目的目标、关键结论、踩过的坑。每轮结束会自动追加一行进度，可以直接删改。"
                        : "这一轮任务的临时备注：正在做什么、下一步计划。"
                  }
                  onChange={(e) => setDraft(e.target.value)}
                />

                <div className="mem-actions">
                  <button className="zc-btn primary" disabled={saving} onClick={() => saveLayer()}>
                    {saving ? "保存中…" : "保存记忆"}
                  </button>
                  <button className="zc-btn" onClick={clearLayer}>删除这一层</button>
                  <span className="mem-grow" />
                  <label className="mem-switch" title="关掉后这一层不进入系统提示">
                    <Toggle
                      on={Boolean(params[`mem.${scope}`])}
                      onChange={(v) => saveParam(`mem.${scope}`, v)}
                    />
                    <span>注入系统提示</span>
                  </label>
                </div>
              </Card>

              <Card title="本轮注入预览">
                <div className="mem-meta">
                  <span>{mem?.effective.tokens ?? 0} tokens · {mem?.effective.chars ?? 0} 字符</span>
                  <button className="zc-btn" onClick={() => setShowPreview((v) => !v)}>
                    {showPreview ? "收起" : "展开全文"}
                  </button>
                </div>
                {showPreview ? (
                  <pre className="mem-preview">{mem?.effective.text || "（三层都为空，或都被关掉了）"}</pre>
                ) : (
                  <div className="mem-hint">
                    记忆拼在系统提示末尾，一轮只拼一次；拼装后的完整文本可以展开核对。
                  </div>
                )}
              </Card>

              {scope === "session" && (
                <Card title="自动摘要（来自事件日志）">
                  {(mem?.auto?.length ?? 0) === 0 && <div className="zc-empty">这一轮还没有记录。</div>}
                  <ul className="mem-auto">
                    {mem?.auto?.slice().reverse().map((t) => (
                      <li key={t.turnId}>
                        <span className="ma-time">{t.at ? new Date(t.at).toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—"}</span>
                        <span className="ma-text">{t.text}</span>
                        <span className="ma-files">{t.files ? `${t.files} 个文件` : "无改动"}</span>
                      </li>
                    ))}
                  </ul>
                  <div className="mem-hint">
                    这部分不注入上下文——原对话本来就在历史里；它用于回顾，以及压缩后对账。
                  </div>
                </Card>
              )}

              <Card title="自动记录">
                <ParamRows items={schema.filter((i) => i.key === "mem.autoGroup" || i.key === "mem.maxChars")} values={params} onChange={saveParam} />
              </Card>
            </>
          )}

          {section === "context" && (
            <>
              <Card title="窗口与压缩">
                <ParamRows
                  items={schema.filter((i) => i.group === "context" && !i.key.startsWith("ctx.spill") && !i.advanced)}
                  values={params}
                  onChange={saveParam}
                />
                <details className="param-advanced">
                  <summary>高级参数</summary>
                  <ParamRows
                    items={schema.filter((i) => i.group === "context" && !i.key.startsWith("ctx.spill") && i.advanced)}
                    values={params}
                    onChange={saveParam}
                  />
                </details>
              </Card>

              <Card title="大结果落盘">
                <ParamRows
                  items={schema.filter((i) => i.key.startsWith("ctx.spill"))}
                  values={params}
                  onChange={saveParam}
                />
              </Card>

              <Card title="当前任务占用">
                {!sid && <div className="zc-empty">还没有打开任务。</div>}
                {sid && (
                  <>
                    <div className="ctx-line">
                      <span className="ctx-track"><span className="ctx-fill" style={{ width: `${Math.min(100, Math.round((ctxInfo?.ratio ?? 0) * 100))}%` }} /></span>
                      <span className="ctx-num">{ctxInfo?.tokens ?? 0} / {ctxInfo?.budget ?? 0}</span>
                      <span className="ctx-turn">{(ctxInfo?.messages ?? 0)} 条消息</span>
                    </div>
                    <Row label="压缩触发点" desc="达到这个 token 数就按选定方式处理">
                      <span className="zc-muted">{(ctxInfo?.triggerTokens ?? 0).toLocaleString()} tokens</span>
                    </Row>
                    <Row label="记忆占用" desc="三层记忆本轮注入的量，计入同一个预算">
                      <span className="zc-muted">{ctxInfo?.memTokens ?? 0} tokens</span>
                    </Row>
                    <Row label="当前方式" desc="summary = 摘要压缩；clear = 清理旧工具结果；off = 不压缩">
                      <span className="zc-muted">{ctxInfo?.strategy ?? String(params["ctx.strategy"] ?? "summary")}</span>
                    </Row>
                  </>
                )}
              </Card>
            </>
          )}

          {section === "permissions" && (
            <>
              <Card title="默认权限">
                <div className="perm-presets">
                  {(status?.permissions?.presets || []).map((p) => {
                    const on = params["perm.mode"] === p.mode && params["perm.approval"] === p.approval;
                    return (
                      <button
                        key={p.mode}
                        className={`perm-card${on ? " on" : ""}`}
                        onClick={() => savePair({ "perm.mode": p.mode, "perm.approval": p.approval })}
                      >
                        <span className={`perm-dot ${p.mode}`} />
                        <b>{p.name}</b>
                        <small>{p.desc}</small>
                        {on && <span className="perm-on">当前默认</span>}
                      </button>
                    );
                  })}
                </div>
                <div className="mem-hint">
                  这是<b>新任务</b>的默认值。单个任务可以在输入框左下角随时切换，互不影响；
                  切换会写进该任务的事件日志，事后能查。
                </div>
              </Card>
              <Card title="沙箱与审批参数">
                <ParamRows
                  items={schema.filter((i) => i.group === "permission" && ["perm.mode", "perm.approval", "perm.timeout", "perm.allowTools", "perm.denyCommands"].includes(i.key))}
                  values={params}
                  onChange={saveParam}
                />
              </Card>
              <Card title="命令执行">
                <ParamRows
                  items={schema.filter((i) => i.group === "permission" && i.key.startsWith("shell."))}
                  values={params}
                  onChange={saveParam}
                />
                <div className="zc-empty">
                  命令由权限守卫统一拦截：只读模式直接拒绝，工作区写入与完全访问按审批策略询问。
                  拒绝列表是最后一道闸，不是容器级隔离。
                </div>
              </Card>
              <Card title="数据边界">
                <Row label="写盘范围" desc="工作区写入模式下的边界">
                  <code className="zc-code">当前分组文件夹</code>
                </Row>
                <Row label="越界访问" desc="绝对路径 / ../ 逃逸">
                  <span className="zc-badge">默认拒绝</span>
                </Row>
                <Row label="审批记录" desc="每次允许/拒绝都进事件日志">
                  <span className="zc-muted">可在任务轨迹里回看</span>
                </Row>
              </Card>
            </>
          )}

          {section === "web" && (
            <>
              <Card title="搜索提供方">
                <Row label="当前状态" desc="提供方决定来源质量与是否需要密钥">
                  <span className={`zc-badge${status?.web?.configured ? " ok" : ""}`}>
                    {status?.web?.provider || String(params["web.provider"] || "bing")}
                  </span>
                </Row>
                <ParamRows
                  items={schema.filter((i) => i.group === "web")}
                  values={params}
                  onChange={saveParam}
                />
                <div className="mem-actions">
                  <button className="zc-btn primary" onClick={testWeb} disabled={testing}>
                    {testing ? "测试中…" : "测试搜索"}
                  </button>
                  <span className="mem-hint">用「LangGraph」跑一次，检查来源是否返回。</span>
                </div>
              </Card>
              <Card title="结果里的来源">
                <ol className="mem-order">
                  <li><b>标题</b><span>提供方返回的页面标题，缺失时用域名兜底。</span></li>
                  <li><b>URL</b><span>可点击回到原文；模型引用时必须保留。</span></li>
                  <li><b>摘要</b><span>提供方给出的片段，用来判断是否值得打开。</span></li>
                  <li><b>时间</b><span>发布时间（有则显示），用于判断信息新旧。</span></li>
                </ol>
                <div className="zc-empty">
                  搜索面板的「网页」页与工具调用卡都用同一份来源结构——不存在"界面有来源、模型没来源"的两套数据。
                </div>
              </Card>
              <Card title="抓取边界">
                <Row label="协议" desc="只允许公开 HTTP(S)">
                  <span className="zc-muted">http / https</span>
                </Row>
                <Row label="内网地址" desc="私有网段、环回、链路本地">
                  <span className="zc-badge">拒绝</span>
                </Row>
                <Row label="重定向" desc="逐跳重新校验目标地址">
                  <span className="zc-muted">最多 3 跳</span>
                </Row>
                <Row label="响应体" desc="超过上限截断，不无限下载">
                  <span className="zc-muted">{Number(params["web.fetchBytes"] || 0).toLocaleString()} 字节</span>
                </Row>
              </Card>
            </>
          )}

          {section === "personalization" && (
            <>
              <Card title="自定义指令">
                <ParamRows items={schema.filter((i) => i.group === "prompt")} values={params} onChange={saveParam} />
                <div className="mem-hint">
                  拼装顺序：基础系统提示 → 这里的追加指令 → 三层记忆。冲突时以用户当前消息为准。
                </div>
              </Card>
              <Card title="当前生效的注入顺序">
                <ol className="mem-order">
                  <li><b>系统角色</b><span>内置提示：调用工具后基于真实结果回答，不编造。</span></li>
                  <li><b>追加指令</b><span>{String(params["prompt.append"] || "").trim() ? "已设置，见上" : "未设置"}</span></li>
                  <li><b>全局记忆</b><span>{layerOf("global")?.tokens ?? 0} tokens · {params["mem.global"] ? "注入中" : "已关闭"}</span></li>
                  <li><b>组内记忆</b><span>{layerOf("group")?.tokens ?? 0} tokens · {params["mem.group"] ? "注入中" : "已关闭"}</span></li>
                  <li><b>本次对话记忆</b><span>{layerOf("session")?.tokens ?? 0} tokens · {params["mem.session"] ? "注入中" : "已关闭"}</span></li>
                </ol>
                <div className="mem-hint">打开「记忆」页可以逐层编辑，并预览拼好的完整文本。</div>
              </Card>
            </>
          )}

          {section === "behavior" && (
            <Card title="Agent 行为">
              <Row label="工具搜索" desc="工具多时按需检索，而不是全量注入">
                <Toggle on={s.toolSearch} onChange={(v) => patch({ toolSearch: v })} />
              </Row>
              <Row label="提问后自动继续" desc="模型提问时自动选择首个选项">
                <Toggle on={s.autoContinue} onChange={(v) => patch({ autoContinue: v })} />
              </Row>
              <Row label="回复语言" desc="Agent 回复使用的语言">
                <select className="zc-select" value={s.replyLang} onChange={(e) => patch({ replyLang: e.target.value })}>
                  <option>中文</option><option>English</option>
                </select>
              </Row>
              <Row label="权限模式" desc="沙箱边界与审批策略是一组真实设置，不是本地开关">
                <button className="zc-btn" onClick={() => go("permissions")}>
                  打开「权限与沙箱」
                </button>
              </Row>
            </Card>
          )}

          {section === "subagents" && (
            <Card title="子智能体">
              <Row label="启用子智能体" desc="允许主 Agent 派生并行子任务">
                <Toggle on={s.subagents} onChange={(v) => patch({ subagents: v })} />
              </Row>
              <Row label="默认模型" desc="子智能体继承主模型">
                <span className="zc-muted">{String(params["model.name"] ?? s.model)}</span>
              </Row>
              <Row label="工具权限" desc="子智能体可用工具集">
                <span className="zc-muted">继承父级</span>
              </Row>
            </Card>
          )}

          {section === "plugins" && (
            <Card title="插件">
              <Row label="已安装" desc="本地插件与技能包">
                <span className="zc-muted">0 个</span>
              </Row>
              <Row label="市场源" desc="插件市场地址">
                <button className="zc-btn" onClick={() => onToast("添加市场源待接入")}>添加源</button>
              </Row>
              <Row label="自动推荐" desc="根据任务推荐插件">
                <Toggle on={false} onChange={() => {}} />
              </Row>
              <div className="zc-empty">还没有安装插件。添加市场源后在这里管理。</div>
            </Card>
          )}

          {section === "mcp" && (
            <Card title="MCP 服务器">
              <Row label="服务器列表" desc="stdio / HTTP / SSE">
                <span className="zc-muted">0 个</span>
              </Row>
              <Row label="自动连接" desc="启动时连接工作区 MCP">
                <Toggle on onChange={() => {}} />
              </Row>
              <div className="zc-empty">添加 MCP 服务器后，工具会在启动时自动发现。</div>
            </Card>
          )}

          {(section === "skills" || section === "commands" || section === "hooks") && (
            <Card title={current?.label || ""}>
              <div className="zc-empty">{current?.desc}。当前为空，支持本地目录与 .md 文件。</div>
            </Card>
          )}

          {section === "browser" && (
            <Card title="浏览器">
              <Row label="内置浏览器" desc="允许 Agent 打开网页并读取内容">
                <Toggle on onChange={() => {}} />
              </Row>
              <Row label="导入 Chrome 数据" desc="一次性导入 Cookie 与登录态">
                <button className="zc-btn" onClick={() => onToast("导入待接入")}>导入</button>
              </Row>
              <Row label="清理浏览数据" desc="清除缓存与站点数据">
                <button className="zc-btn" onClick={() => onToast("清理待接入")}>清理</button>
              </Row>
            </Card>
          )}

          {section === "computer" && (
            <Card title="电脑控制">
              <Row label="桌面操作" desc="截图、点击、输入（需要授权）">
                <Toggle on={false} onChange={() => onToast("桌面控制未启用")} />
              </Row>
              <div className="zc-empty">当前运行形态不提供系统级沙箱，启用前请确认权限范围。</div>
            </Card>
          )}

          {section === "remote" && (
            <Card title="远程设备">
              <div className="zc-empty">SSH / WSL 远程工作区未启用。本地工作区可直接使用。</div>
            </Card>
          )}

          {section === "shortcuts" && (
            <Card title="键盘快捷键">
              <Row label="命令中心" desc="打开全局命令搜索"><kbd className="zc-kbd">Ctrl K</kbd></Row>
              <Row label="新建任务" desc="在当前工作区新建"><kbd className="zc-kbd">Ctrl N</kbd></Row>
              <Row label="打开工作区" desc="选择本地目录"><kbd className="zc-kbd">Ctrl O</kbd></Row>
              <Row label="任务内查找" desc="在当前会话中搜索"><kbd className="zc-kbd">Ctrl F</kbd></Row>
            </Card>
          )}

          {section === "index" && (
            <Card title="索引库">
              <Row label="工作区索引" desc="文件与符号索引状态">
                <span className="zc-badge ok">就绪</span>
              </Row>
              <Row label="重建索引" desc="文件变更后可手动重建">
                <button className="zc-btn" onClick={() => onToast("重建索引待接入")}>重建</button>
              </Row>
            </Card>
          )}

          {section === "usage" && (
            <Card title="使用统计">
              <Row label="请求数" desc="本次进程累计"><span className="zc-muted">{status?.usage?.requests ?? 0}</span></Row>
              <Row label="工具调用" desc="本次进程累计"><span className="zc-muted">{status?.usage?.tool_calls ?? 0}</span></Row>
              <Row label="可用工具" desc="当前注册的工具"><span className="zc-muted">{status?.tools?.length ?? 0} 个</span></Row>
            </Card>
          )}
        </div>
      </main>
    </div>
  );
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="zc-card">
      <h2>{title}</h2>
      <div className="zc-card-body">{children}</div>
    </section>
  );
}

function Row({ label, desc, children }: { label: string; desc?: string; children: React.ReactNode }) {
  return (
    <div className="zc-row">
      <div className="zc-row-info"><b>{label}</b>{desc && <small>{desc}</small>}</div>
      <div className="zc-row-ctl">{children}</div>
    </div>
  );
}

function Toggle({ on, onChange }: { on: boolean; onChange: (v: boolean) => void }) {
  return <button className={`zc-toggle${on ? " on" : ""}`} onClick={() => onChange(!on)} aria-pressed={on}><i /></button>;
}

function Segmented({ value, options, onChange }: { value: string; options: [string, string][]; onChange: (v: string) => void }) {
  return (
    <div className="zc-seg">
      {options.map(([v, label]) => (
        <button key={v} className={value === v ? "on" : ""} onClick={() => onChange(v)}>{label}</button>
      ))}
    </div>
  );
}

/** schema 驱动的参数行：后端加参数，这里自动出现一行，不需要改前端 */
function ParamRows({
  items, values, onChange,
}: {
  items: ParamSpec[];
  values: Record<string, unknown>;
  onChange: (key: string, value: unknown) => void;
}) {
  if (items.length === 0) return null;
  return (
    <>
      {items.map((item) => {
        const value = values[item.key];
        return (
          <Row key={item.key} label={item.label} desc={item.desc}>
            <ParamControl item={item} value={value} onChange={(v) => onChange(item.key, v)} />
          </Row>
        );
      })}
    </>
  );
}

function ParamControl({
  item, value, onChange,
}: {
  item: ParamSpec;
  value: unknown;
  onChange: (v: unknown) => void;
}) {
  // 数字/文本用本地草稿：边输入边保存会触发服务端钳制，输入框会被弹回
  //（比如刚敲下 "4"，服务端按最小 8000 回写，光标就跳了）
  const [draft, setDraft] = useState<string | null>(null);
  const timer = useRef<number | null>(null);
  const num = Number(value ?? 0);
  const shown = draft ?? String(num);

  useEffect(() => {
    setDraft(null);
  }, [value]);

  useEffect(() => () => { if (timer.current) window.clearTimeout(timer.current); }, []);

  function later(v: number | string, delay = 500) {
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => onChange(v), delay);
  }

  if (item.kind === "bool") {
    return <Toggle on={Boolean(value)} onChange={onChange} />;
  }
  if (item.kind === "enum") {
    return (
      <Segmented
        value={String(value ?? "")}
        options={item.options ?? []}
        onChange={onChange}
      />
    );
  }
  if (item.kind === "text") {
    return (
      <textarea
        className="param-text"
        value={draft ?? String(value ?? "")}
        placeholder="留空 = 使用框架默认"
        spellCheck={false}
        onChange={(e) => { setDraft(e.target.value); later(e.target.value, 800); }}
        onBlur={() => { if (draft !== null) onChange(draft); }}
      />
    );
  }
  // int / float：滑块 + 数字框，两边同步；数字框失焦或回车才提交
  const step = item.step ?? (item.kind === "int" ? 1 : 0.1);
  return (
    <div className="param-num">
      <input
        type="range"
        min={item.min}
        max={item.max}
        step={step}
        value={num}
        onChange={(e) => {
          const v = Number(e.target.value);
          setDraft(String(v));
          later(v, 260);
        }}
      />
      <input
        type="number"
        className="param-input"
        min={item.min}
        max={item.max}
        step={step}
        value={shown}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => {
          if (draft === null) return;
          const v = Number(draft);
          if (!Number.isNaN(v)) onChange(v);
          setDraft(null);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") (e.target as HTMLInputElement).blur();
        }}
      />
      {item.unit && <span className="param-unit">{item.unit}</span>}
    </div>
  );
}
