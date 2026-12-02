"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ACCENTS, DEFAULT_SETTINGS, applyTheme, loadSettings, type Accent, type Settings } from "./settings";
import { API_URL, API_URL_TUNNEL } from "./api";
import type { ContextInfo, HooksState, McpState, MemoryData, MemoryLayer, ParamSpec } from "./api";
import type { GroupMeta, SessionMeta } from "./useSessions";
import { Icon } from "./icons";
import AutomationsSection from "./AutomationPage";
import AgentsSection from "./AgentsSection";
import ToolsSection from "./ToolsSection";
import SkillsSection from "./SkillsSection";
import WorkflowsSection from "./WorkflowsSection";
import ProvidersSection from "./ProvidersSection";
import FloatWindow from "./FloatWindow";

import { PINNABLE, SECTION_BY_ID, SETTINGS_ITEMS, type SettingsItem, type SettingsSection } from "./settingsNav";

/** 兼容旧引用：栏目表已迁到 settingsNav.ts（左侧快捷栏与这里共用一份） */
export { SETTINGS_ITEMS };
export type { SettingsSection };

type Ext = Settings & {
  showThought: boolean;
  showTodo: boolean;
  memory: boolean;
  permission: "full" | "ask";
};

const EXT_KEY = "c4e.settings.v1";
const DEFAULTS: Ext = {
  ...DEFAULT_SETTINGS,
  showThought: true, showTodo: true, memory: true,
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

  /** 子智能体"项目级"作用域落在哪个分组：优先当前会话的分组 */
  const currentGroupId = useMemo(
    () => sessions.find((x) => x.id === activeSessionId)?.groupId || groups[0]?.id || "",
    [sessions, activeSessionId, groups],
  );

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
  /** 手动压缩进行中：按钮禁用，避免连点发两次模型调用 */
  const [compacting, setCompacting] = useState(false);

  /** 单独抽出来：压缩成功后要就地刷新，而不是等下一次依赖变化 */
  const loadCtx = useCallback(async (id: string) => {
    try {
      const d = await fetch(API_URL.context(id), { cache: "no-store" }).then((r) => r.json());
      setCtxInfo(d as ContextInfo);
    } catch {
      setCtxInfo(null);
    }
  }, []);

  // MCP 服务器状态：连上几个、发现多少工具、为什么起不来
  const [mcpState, setMcpState] = useState<McpState | null>(null);
  const [mcpBusy, setMcpBusy] = useState(false);

  // Hooks：两层配置 + 项目 hook 的信任审批
  const [hookState, setHookState] = useState<HooksState | null>(null);
  const [hookBusy, setHookBusy] = useState("");

  // XWiki（实验室 Wiki 的接入配置；密码后端只回掩码，见 api/main.py GET /api/settings）
  const [xw, setXw] = useState({ baseUrl: "", user: "", password: "", wiki: "xwiki" });
  // 远程访问隧道（frp）：状态 + 可编辑配置（token 恒打码，回传原样即不改动）
  const [tun, setTun] = useState<Record<string, unknown> | null>(null);
  const [tunCfg, setTunCfg] = useState({ serverAddr: "", remotePort: 18080 });
  const [tunBusy, setTunBusy] = useState("");
  const [xwSaving, setXwSaving] = useState(false);
  const [wikiWin, setWikiWin] = useState(false);
  const loadHooks = useCallback(async () => {
    try {
      setHookState(await fetch(API_URL.hooks, { cache: "no-store" }).then((r) => r.json()));
    } catch {
      setHookState(null);
    }
  }, []);
  useEffect(() => {
    if (open && section === "hooks") void loadHooks();
  }, [open, section, loadHooks]);
  async function hookTrust(digest: string, grant: boolean) {
    setHookBusy(digest);
    try {
      await fetch(grant ? API_URL.hooksTrust : API_URL.hooksRevoke, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ digest }),
      });
      await loadHooks();
    } finally {
      setHookBusy("");
    }
  }

  const loadMcp = useCallback(async () => {
    try {
      const d: McpState = await fetch(API_URL.mcp, { cache: "no-store" }).then((r) => r.json());
      setMcpState(d);
    } catch {
      setMcpState(null);
    }
  }, []);

  useEffect(() => {
    if (!open || section !== "mcp") return;
    void loadMcp();
    // 起进程要几秒：轮询到没有 starting 为止，别让用户手动刷新
    const timer = window.setInterval(() => {
      void fetch(API_URL.mcp, { cache: "no-store" })
        .then((r) => r.json())
        .then((d: McpState) => {
          setMcpState(d);
          if (!d.servers.some((s) => s.status === "starting")) window.clearInterval(timer);
        })
        .catch(() => {});
    }, 1500);
    return () => window.clearInterval(timer);
  }, [open, section, loadMcp]);

  async function reloadMcp() {
    setMcpBusy(true);
    try {
      const r = await fetch(API_URL.mcpReload, { method: "POST" });
      const d = await r.json();
      if (!r.ok) {
        onToast(`重连失败：${d.detail || d.error || r.status}`);
      } else {
        setMcpState({ ...d, configured: d.servers?.length ?? 0 });
        onToast(`已重连：${d.ready ?? 0} 个服务器，${d.tools ?? 0} 个工具`);
      }
    } catch (e) {
      onToast(`重连失败：${e}`);
    } finally {
      setMcpBusy(false);
    }
  }

  /** 参数值与 schema 一起拉：供应商那边切了模型，这里要跟着刷新 */
  const reloadParams = useCallback(async () => {
    try {
      const r = await fetch(API_URL.settingsSchema, { cache: "no-store" });
      const d = (await r.json()) as { schema?: ParamSpec[]; values?: Record<string, unknown> };
      setSchema(d.schema ?? []);
      setParams(d.values ?? {});
    } catch { /* 内核不在线时保持上一次的值，不把界面清空 */ }
  }, []);

  useEffect(() => {
    if (!open) return;
    setS(loadExt());
    const target = (initial as SettingsSection) || "general";
    if (SETTINGS_ITEMS.some((i) => i.id === target)) setSection(target);

    // 运行参数：值和 schema 一起拿，前端不猜范围
    void reloadParams();

    // 本地缓存先渲染，再从服务端拉一次：设置属于账号级偏好，换设备也该在
    fetch(API_URL.settings, { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { settings?: Record<string, unknown> }) => {
        const remote = d.settings || {};
        if (Object.keys(remote).length === 0) return;
        // xwiki.* 不并入 Ext（不进 localStorage——凭据只在服务端 KV 一份）
        const extPart = Object.fromEntries(
          Object.entries(remote).filter(([k]) => !k.startsWith("xwiki.")),
        );
        const merged = { ...loadExt(), ...(extPart as Partial<Ext>) };
        setS(merged);
        localStorage.setItem(EXT_KEY, JSON.stringify(merged));
        applyTheme(merged);
        setXw((p) => ({
          ...p,
          baseUrl: String(remote["xwiki.baseUrl"] || ""),
          user: String(remote["xwiki.user"] || ""),
          password: String(remote["xwiki.password"] || ""),
          wiki: String(remote["xwiki.wiki"] || "xwiki"),
        }));
      })
      .catch(() => {});
    fetch(API_URL_TUNNEL.status)
      .then((r: Response) => r.json())
      .then((d: Record<string, unknown>) => {
        setTun(d);
        const c = (d.config || {}) as Record<string, unknown>;
        setTunCfg({ serverAddr: String(c.serverAddr || ""), remotePort: Number(c.remotePort) || 18080 });
      })
      .catch(() => setTun({ error: "unreachable" }));
  }, [open, initial, reloadParams]);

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
    void loadCtx(sid);
  }, [open, section, sid, params["ctx.budget"], params["ctx.compactAt"], loadCtx]);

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
    applyTheme(next);
    // 广播给 ChatView 等消费方：showThought/showTodo 是即时生效的显示开关
    window.dispatchEvent(new CustomEvent("c4e-settings-changed", { detail: next }));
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

  /** XWiki 配置保存：只发 xwiki.* 四个键；密码仍是掩码 = 没改，不发（后端同样拦） */
  async function saveXwiki() {
    setXwSaving(true);
    try {
      const payload: Record<string, string> = {
        "xwiki.baseUrl": xw.baseUrl.trim(),
        "xwiki.user": xw.user.trim(),
        "xwiki.wiki": xw.wiki.trim() || "xwiki",
      };
      const masked = "••••••••";
      if (xw.password && xw.password !== masked) payload["xwiki.password"] = xw.password;
      await fetch(API_URL.settings, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ settings: payload }),
      });
      onToast("XWiki 配置已保存，智能体下轮可直接调用");
    } catch {
      onToast("保存失败，请检查内核是否在线");
    } finally {
      setXwSaving(false);
    }
  }

  async function tunnelAction(action: "start" | "stop") {
    setTunBusy(action);
    try {
      const r = await fetch(action === "start" ? API_URL_TUNNEL.start : API_URL_TUNNEL.stop, { method: "POST" });
      const d: Record<string, unknown> = await r.json();
      setTun(d);
    } finally {
      setTunBusy("");
    }
  }
  async function saveTunnel() {
    setTunBusy("save");
    try {
      const cur = ((tun?.config || {}) as Record<string, unknown>);
      const r = await fetch(API_URL_TUNNEL.status, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          serverAddr: tunCfg.serverAddr.trim(),
          remotePort: Number(tunCfg.remotePort) || 18080,
          token: String(cur.token || "•••"),  // 打码原样回传 = 不改动
        }),
      });
      const d: Record<string, unknown> = await r.json();
      setTun(d);
    } finally {
      setTunBusy("");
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

  /**
   * 左侧栏钉选（用户特化，2026-12-01）：勾上就加在末尾，取消就摘掉。
   * 只动 navPinned 一个键，其它偏好原样带上——patch 写的是整份 settings。
   */
  function togglePin(id: string, on: boolean) {
    const cur = s.navPinned || [];
    if (on === cur.includes(id)) return;
    patch({ navPinned: on ? [...cur, id] : cur.filter((x) => x !== id) });
  }

  /** 上下移动：数组顺序就是左侧栏自上而下的顺序 */
  function movePin(id: string, dir: -1 | 1) {
    const cur = [...(s.navPinned || [])];
    const i = cur.indexOf(id);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= cur.length) return;
    [cur[i], cur[j]] = [cur[j], cur[i]];
    patch({ navPinned: cur });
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
          <button className="sn-back" onClick={onClose} title="返回工作区" aria-label="返回工作区">
            <Icon name="chevronRight" size={15} className="flip-x" />
          </button>
          <span className="sn-title">设置</span>
        </div>

        <div className="sn-search">
          <Icon name="search" size={14} />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜索设置" />
          {q && (
            <button onClick={() => setQ("")} title="清空" aria-label="清空">
              <Icon name="close" size={13} />
            </button>
          )}
        </div>

        <div className="sn-scroll">
          {q ? (
            <div className="sn-results">
              {filtered.length === 0 && <div className="sn-empty">没有匹配的设置</div>}
              {filtered.map((i) => (
                <button key={i.id} className={`sn-item${i.id === section ? " on" : ""}`} onClick={() => { go(i.id); setQ(""); }}>
                  <span className="sn-ico"><Icon name={i.icon} size={15} /></span>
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
                    <span className="sn-ico"><Icon name={i.icon} size={15} /></span>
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
                    <span className="sn-ico"><Icon name={it.icon} size={14} /></span><span className="sn-label">{it.label}</span>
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
              <Row label="界面语言" desc="开发中：当前版本仅简体中文">
                <select className="zc-select" value="zh-CN" disabled title="功能开发中">
                  <option value="zh-CN">简体中文</option>
                  <option value="en">English（开发中）</option>
                </select>
              </Row>
              <Row label="数据目录" desc="会话、工作区与索引的本地存储位置">
                <code className="zc-code">{status?.storage || "sqlite://./data/checkpoints.sqlite"}</code>
              </Row>
              <Row label="自动更新" desc="开源构建固定关闭，不联网检查新版本">
                <Toggle on={false} onChange={() => onToast("开源构建默认关闭自动更新")} />
              </Row>
              <Row label="通知" desc="开发中：任务完成提醒尚未接入">
                <Toggle on={false} onChange={() => onToast("通知功能开发中")} />
              </Row>
            </Card>
          )}

          {section === "appearance" && (
            <Card title="外观">
              <Row label="明暗" desc="底色与文字：浅色 / 深色，可与下面的强调色任意组合">
                <Segmented value={s.theme} options={[["light", "浅色"], ["dark", "深色"]]} onChange={(v) => patch({ theme: v as "light" | "dark" })} />
              </Row>
              <Row label="强调色" desc="按钮、开关、链接与聚焦边框的颜色；主色结构不变">
                <div className="accent-picker">
                  {ACCENTS.map((a) => (
                    <button
                      key={a.id}
                      className={`accent-dot${(s.accent || "mono") === a.id ? " on" : ""}`}
                      style={{
                        ["--dot" as string]: a.dot,
                        ["--dot-bg" as string]: s.theme === "dark" ? a.bgDark : a.bgLight,
                      }}
                      title={`${a.label}（${a.from}）`}
                      aria-label={a.label}
                      aria-pressed={(s.accent || "mono") === a.id}
                      onClick={() => patch({ accent: a.id as Accent })}
                    >
                      <i />
                      <em>{a.label}</em>
                    </button>
                  ))}
                </div>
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

          {section === "nav" && (
            <>
              <Card title="左侧快速入口">
                <p className="zc-note">
                  勾选的栏目会固定在工作区左侧（顺序就是下面的顺序），点一下直接打开对应设置页。
                  「新建任务」「搜索」始终在顶部，不占这里的位置；记忆、个性化、子智能体这类
                  常用的，钉上去比每次进设置翻要快。
                </p>
                <div className="navpick">
                  {/*
                    已固定的排前面、按固定顺序（就是左侧栏从上到下的顺序），
                    未固定的跟在后面。否则"改顺序"看不出效果——上下移了，
                    行还在原地。上下箭头恒占一格，右边的开关才对得齐。
                  */}
                  {[
                    ...(s.navPinned || [])
                      .map((id) => SECTION_BY_ID[id] as SettingsItem | undefined)
                      .filter((x): x is SettingsItem => Boolean(x)),
                    ...PINNABLE.filter((i) => !(s.navPinned || []).includes(i.id)),
                  ].map((it) => {
                    const at = (s.navPinned || []).indexOf(it.id);
                    const on = at >= 0;
                    return (
                      <div key={it.id} className={`navpick-row${on ? " on" : ""}`}>
                        <span className="navpick-ico"><Icon name={it.icon} size={15} /></span>
                        <span className="navpick-info">
                          <b>{it.label}</b>
                          <small>{it.desc}</small>
                        </span>
                        <span className="navpick-order">
                          {on && (
                            <>
                              <button
                                type="button"
                                disabled={at === 0}
                                onClick={() => movePin(it.id, -1)}
                                title="上移"
                                aria-label="上移"
                              >
                                <Icon name="chevronDown" size={12} className="flip-up" />
                              </button>
                              <button
                                type="button"
                                disabled={at === (s.navPinned || []).length - 1}
                                onClick={() => movePin(it.id, 1)}
                                title="下移"
                                aria-label="下移"
                              >
                                <Icon name="chevronDown" size={12} />
                              </button>
                            </>
                          )}
                        </span>
                        <Toggle on={on} onChange={(v) => togglePin(it.id, v)} />
                      </div>
                    );
                  })}
                </div>
              </Card>

              <Card title="左侧栏效果预览">
                <div className="navpick-preview">
                  <span className="npv-fixed">新建任务</span>
                  <span className="npv-fixed">搜索</span>
                  {(s.navPinned || []).map((id) => {
                    const it = SECTION_BY_ID[id];
                    if (!it) return null;
                    return (
                      <span key={id} className="npv-item">
                        <Icon name={it.icon} size={13} />
                        {it.label}
                      </span>
                    );
                  })}
                  {(s.navPinned || []).length === 0 && (
                    <span className="npv-hint">还没钉任何栏目，左侧栏只剩新建任务与搜索</span>
                  )}
                </div>
              </Card>
            </>
          )}

          {section === "models" && (
            <>
              <Card title="提供者">
                <p className="zc-note">
                  提供者端点、API 密钥和模型管理。密钥只存本机，接口只回掩码。
                </p>
                <ProvidersSection onToast={onToast} onApplied={() => void reloadParams()} />
              </Card>
              <Card title="采样参数">
                {/* model.name 已经由上面的模型卡片管，别再出现一个下拉 */}
                <ParamRows
                  items={schema.filter((i) => i.group === "model" && i.key !== "model.name")}
                  values={params}
                  onChange={saveParam}
                />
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
                      <span className="ctx-num">会话 {ctxInfo?.tokens ?? 0} / {ctxInfo?.budget ?? 0}</span>
                      <span className="ctx-turn">{(ctxInfo?.messages ?? 0)} 条消息</span>
                      {ctxInfo?.compacted && ctxInfo?.rawTokens ? (
                        <span className="ctx-mem">压缩前 {ctxInfo.rawTokens}</span>
                      ) : null}
                    </div>
                    {/* 占用明细：只给总数时用户不知道该压哪一块。
                        数字都是估算（CJK 按 1 token/字），用于横向比较已经够。 */}
                    {ctxInfo?.breakdown && (
                      <div className="ctx-breakdown">
                        {[
                          ["工具结果", ctxInfo.breakdown.tools],
                          ["对话文本", ctxInfo.breakdown.text],
                          ["系统提示", ctxInfo.breakdown.system],
                          ["记忆", ctxInfo.breakdown.memory],
                          ["约定文件", ctxInfo.breakdown.instructions],
                        ]
                          .filter(([, v]) => Number(v) > 0)
                          .sort((a, b) => Number(b[1]) - Number(a[1]))
                          .map(([label, v]) => (
                            <div className="ctx-bd-item" key={String(label)}>
                              <span>{label}</span>
                              <span className="ctx-bd-num">{Number(v).toLocaleString()}</span>
                            </div>
                          ))}
                      </div>
                    )}
                    {/* 明细各项相加 = 模型本轮实际输入。两套口径摆在一起，
                        用户才能理解"为什么占用条只有 28、明细却有一千"：
                        系统提示与记忆每轮固定带上，压缩动不了它们。 */}
                    {ctxInfo?.breakdown && (
                      <div className="ctx-note">
                        模型本轮实际输入约 {(ctxInfo.totalTokens ?? 0).toLocaleString()} tokens；
                        压缩只减少「会话」那 {(ctxInfo.tokens ?? 0).toLocaleString()}，
                        上面几项每轮固定带上。
                      </div>
                    )}
                    <Row label="压缩触发点" desc="达到这个 token 数就按选定方式处理">
                      <span className="zc-muted">{(ctxInfo?.triggerTokens ?? 0).toLocaleString()} tokens</span>
                    </Row>
                    <Row label="先裁旧工具结果" desc="分层压缩的前置阶段：到比例先裁历史里的工具输出，不调模型">
                      <span className="zc-muted">
                        {ctxInfo?.prune
                          ? `开 · ${(ctxInfo?.pruneTokens ?? 0).toLocaleString()} tokens`
                          : "关"}
                      </span>
                    </Row>
                    <Row label="记忆占用" desc="三层记忆本轮注入的量，计入同一个预算">
                      <span className="zc-muted">{ctxInfo?.memTokens ?? 0} tokens</span>
                    </Row>
                    <Row label="当前方式" desc="summary = 先裁工具结果再摘要；clear = 只裁不摘要；off = 不压缩">
                      <span className="zc-muted">{ctxInfo?.strategy ?? String(params["ctx.strategy"] ?? "summary")}</span>
                    </Row>
                    <Row label="手动压缩" desc="立刻把较早的对话压成一条摘要；原文不删，只是模型不再看到">
                      <button
                        type="button"
                        className="zc-btn"
                        disabled={!sid || compacting}
                        onClick={async () => {
                          if (!sid || compacting) return;
                          setCompacting(true);
                          try {
                            const r = await fetch(API_URL.compact(sid), { method: "POST" });
                            const d = await r.json().catch(() => ({}));
                            if (!r.ok) throw new Error(d.detail || "压缩失败");
                            onToast(`已压缩 ${d.items ?? 0} 条，省下 ${d.saved ?? 0} tokens`);
                            await loadCtx(sid);
                          } catch (e) {
                            onToast(e instanceof Error ? e.message : "压缩失败");
                          } finally {
                            setCompacting(false);
                          }
                        }}
                      >
                        {compacting ? "压缩中…" : "立即压缩"}
                      </button>
                    </Row>
                    {ctxInfo?.compaction?.count ? (
                      <Row label="压缩记录" desc="压过几次、最近一次压掉多少">
                        <span className="zc-muted">
                          {ctxInfo.compaction.count} 次 · 上次 {ctxInfo.compaction.last?.items ?? 0} 条 / 省{" "}
                          {ctxInfo.compaction.last?.saved ?? 0} tokens
                        </span>
                      </Row>
                    ) : null}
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

          {section === "xwiki" && (
            <>
              <Card title="XWiki 接入">
                <Row label="连接状态" desc="地址 + 账号 + 密码齐了才算可用">
                  <span className={`zc-badge${xw.baseUrl && xw.user && xw.password ? " ok" : ""}`}>
                    {xw.baseUrl && xw.user && xw.password ? "已配置" : "未配置"}
                  </span>
                </Row>
                <Row label="Wiki 地址" desc="例：http://your-server:8080/xwiki（不带 /rest）">
                  <input className="npv-input" style={{ width: 260 }} value={xw.baseUrl}
                    onChange={(e) => setXw({ ...xw, baseUrl: e.target.value })}
                    placeholder="http://…" />
                </Row>
                <Row label="用户名" desc="老项目实测：大小写敏感（如 HaiqiangXie）">
                  <input className="npv-input" style={{ width: 200 }} value={xw.user}
                    onChange={(e) => setXw({ ...xw, user: e.target.value })} />
                </Row>
                <Row label="密码" desc="只存本机服务端 KV；这里显示掩码，原样即不改动">
                  <input className="npv-input" style={{ width: 200 }} type="password" value={xw.password}
                    onChange={(e) => setXw({ ...xw, password: e.target.value })} />
                </Row>
                <div className="mem-actions">
                  <button className="zc-btn primary" onClick={() => void saveXwiki()} disabled={xwSaving}>
                    {xwSaving ? "保存中…" : "保存配置"}
                  </button>
                  <button className="zc-btn" onClick={() => setWikiWin(true)} disabled={!xw.baseUrl.trim()}>
                    在悬浮窗打开
                  </button>
                  <a className="zc-btn" href={xw.baseUrl.trim()} target="_blank" rel="noreferrer"
                    title="悬浮窗打不开时的兜底（XWiki 服务器若拒绝被 iframe 嵌入，只能新标签页）">
                    新标签页打开
                  </a>
                </div>
              </Card>
              <Card title="智能体怎么用它">
                <ol className="mem-order">
                  <li><b>wiki_read</b><span>检索 / 读取页面。走 XWQL 直查（老项目实测 Solr 索引会空），中文已自动拆词召回。</span></li>
                  <li><b>wiki_write</b><span>创建 / 追加页面内容，带审批（有副作用工具）。</span></li>
                  <li><b>凭据</b><span>账号密码只存本机服务端，不进 git、不进浏览器 localStorage。</span></li>
                </ol>
                <div className="zc-empty">
                  悬浮窗用 iframe 直接嵌 Wiki 页面；如果你们的 XWiki 配置了 X-Frame-Options
                  拒绝被嵌入，画布会空白——用上面的「新标签页打开」兜底，或改服务器一行配置。
                </div>
              </Card>
            </>
          )}

          {section === "tunnel" && (
            <>
              <Card title="远程访问隧道">
                <Row label="运行状态" desc="frpc 连到实验室服务器（frps 7000），把本机服务映射出去">
                  <span className={`zc-badge${tun?.running ? " ok" : ""}`}>
                    {tun?.running ? "运行中" : (tun?.frpc === false ? "缺 frpc.exe" : "未启动")}
                  </span>
                </Row>
                <Row label="公网地址" desc="同一网段（手机连校园网）直接访问">
                  {tun?.url
                    ? <a className="zc-link" href={String(tun.url)} target="_blank" rel="noreferrer">{String(tun.url)}</a>
                    : <span className="zc-muted">—</span>}
                </Row>
                <Row label="服务器地址" desc="frps 所在主机（默认实验室服务器）">
                  <input className="npv-input" style={{ width: 200 }} value={tunCfg.serverAddr}
                    onChange={(e) => setTunCfg({ ...tunCfg, serverAddr: e.target.value })} />
                </Row>
                <Row label="对外端口" desc="服务器上暴露的端口（8080 llama-server / 8088 C4EAI-HUB / 8090 XWiki 已占）">
                  <input className="npv-input" style={{ width: 120 }} type="number" value={tunCfg.remotePort}
                    onChange={(e) => setTunCfg({ ...tunCfg, remotePort: Number(e.target.value) })} />
                </Row>
                <div className="mem-actions">
                  <button className="zc-btn primary" onClick={() => void tunnelAction("start")}
                    disabled={tunBusy !== "" || Boolean(tun?.running) || tun?.frpc === false}>
                    {tunBusy === "start" ? "启动中…" : "启动隧道"}
                  </button>
                  <button className="zc-btn" onClick={() => void tunnelAction("stop")}
                    disabled={tunBusy !== "" || !tun?.running}>
                    {tunBusy === "stop" ? "停止中…" : "停止隧道"}
                  </button>
                  <button className="zc-btn" onClick={() => void saveTunnel()} disabled={tunBusy !== ""}>
                    {tunBusy === "save" ? "保存中…" : "保存配置"}
                  </button>
                </div>
              </Card>
              <Card title="安全提醒（重要）">
                <div className="zc-empty">
                  隧道会把本机服务暴露到<b>服务器所在网段</b>——开隧道前先到
                  「通用」打开<b>「必须登录」</b>，否则同网段任何人都能匿名使用你的智能体
                  （README 与 app/tunnel.py 注释都有这条）。改完配置需「停止 → 启动」才生效。
                </div>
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
            <>
              <Card title="Agent 行为">
                <Row label="回复语言" desc="在「个性化」里写入自定义指令即可固定回复语言，那里是真实生效的">
                  <button className="zc-btn" onClick={() => go("personalization")}>
                    打开「个性化」
                  </button>
                </Row>
                <Row label="权限模式" desc="沙箱边界与审批策略是一组真实设置，不是本地开关">
                  <button className="zc-btn" onClick={() => go("permissions")}>
                    打开「权限与沙箱」
                  </button>
                </Row>
              </Card>
            </>
          )}

          {section === "subagents" && (
            <>
              <Card title="调度开关">
                <ParamRows
                  items={schema.filter((i) => i.group === "subagents")}
                  values={params}
                  onChange={saveParam}
                />
                <div className="mem-hint">
                  关闭后模型不再拿到 task 工具，正在生成的这一轮不受影响。
                </div>
              </Card>
              <Card title="代理清单">
                <AgentsSection
                  groupId={currentGroupId}
                  groupName={groups.find((g) => g.id === currentGroupId)?.name}
                  onToast={onToast}
                />
              </Card>
            </>
          )}

          {section === "tools" && (
            <>
              <Card title="工具清单">
                <ToolsSection onToast={onToast} />
              </Card>
              <Card title="说明">
                <div className="zc-empty">
                  关掉的工具只是不再出现在模型的工具表里（实现没删，随时开回来）。
                  自定义工具的落盘是 <code className="mcp-inline">data/tools/*.json</code>，
                  执行走和工作台「运行命令」同一条通道，按高风险审批。
                </div>
              </Card>
            </>
          )}

          {section === "skills" && (
            <Card title="技能">
              <SkillsSection onToast={onToast} />
            </Card>
          )}

          {section === "workflows" && (
            <>
              <Card title="工作流">
                <WorkflowsSection onToast={onToast} />
              </Card>
              <Card title="说明">
                <div className="zc-empty">
                  每一步都是一个独立子智能体：看不到主对话，只回一份报告；
                  下一步可以引用上一步的报告（<code className="mcp-inline">{"{{prev}}"}</code>）。
                  这是用户特化——dsh / ZCode 都没有用户可编排的 workflow。
                </div>
              </Card>
            </>
          )}

          {section === "loop" && (
            <>
              <Card title="循环策略">
                <ParamRows
                  items={schema.filter((i) => i.group === "loop")}
                  values={params}
                  onChange={saveParam}
                />
                <div className="mem-hint">
                  改完下一轮生效。这一项直接进 LangGraph 的 recursion_limit：
                  到顶就收尾交结果，不会无限跑。
                </div>
              </Card>
              <Card title="换 Loop（诚实说明）">
                <div className="zc-empty">
                  dsh 的 agent-loop 是一个独立 npm 包（<code className="mcp-inline">@deepseek-ai/dsh-agent-loop</code>），
                  由 <code className="mcp-inline">bundle/base</code> 装配，换 Loop = 换一个包；
                  ZCode 也是插件式内核。
                  <br />
                  本项目是单体内核（LangGraph + create_agent），<b>做不到换包</b>。
                  这里给的是"循环策略可配"：步数上限、工具结果截断、上下文压缩阈值、
                  每轮前后的 Hooks——这些都是真正接进循环的旋钮，不是装饰。
                  想要"换内核"，正确做法是新增一个 provider（另起一个运行时，用同一套事件协议），
                  而不是在设置里放一个假装能换的开关。
                </div>
              </Card>
            </>
          )}

          {section === "automations" && (
            <AutomationsSection onToast={onToast} onRan={() => { /* 触发后任务列表自动刷新 */ }} />
          )}

          {section === "mcp" && (
            <>
              <Card title="连接状态">
                <Row
                  label="已连接 / 配置数"
                  desc="stdio 起子进程，HTTP 直连远程；连不上只影响它自己"
                >
                  <span className={`zc-badge${mcpState?.ready ? " ok" : ""}`}>
                    {mcpState ? `${mcpState.ready} / ${mcpState.configured ?? mcpState.servers.length}` : "读取中…"}
                  </span>
                </Row>
                <Row label="可用工具" desc="已平铺成原生工具，模型直接就能调用">
                  <span className="zc-muted">{mcpState?.tools ?? 0} 个</span>
                </Row>
                {mcpState?.configError && (
                  <div className="mcp-error">配置有问题：{mcpState.configError}</div>
                )}
                <div className="mem-actions">
                  <button className="zc-btn primary" onClick={reloadMcp} disabled={mcpBusy}>
                    {mcpBusy ? "重连中…" : "重新连接"}
                  </button>
                  <span className="mem-hint">改完下面的 JSON 保存即可；连上之后工具表会自己刷新。</span>
                </div>
              </Card>

              <Card title="服务器">
                {!mcpState?.servers.length && (
                  <div className="zc-empty">
                    还没有 MCP 服务器。在下面的配置里加一条，例如
                    <code className="mcp-inline">{`[{"name":"fs","command":"npx","args":["-y","@modelcontextprotocol/server-filesystem","."]}]`}</code>
                  </div>
                )}
                {mcpState?.servers.map((sv) => (
                  <div className="mcp-row" key={sv.name}>
                    <div className="mcp-head">
                      <span className={`mcp-dot ${sv.status}`} />
                      <b>{sv.name}</b>
                      <span className="zc-muted">{sv.transport}</span>
                      <span className="mcp-target" title={sv.target}>{sv.target}</span>
                      <span className="zc-muted" style={{ marginLeft: "auto" }}>
                        {sv.toolCount} 个工具
                      </span>
                    </div>
                    {sv.error && <div className="mcp-error">{sv.error}</div>}
                    {sv.tools.length > 0 && (
                      <div className="mcp-tools">
                        {sv.tools.map((t) => (
                          <span key={t.name} title={t.description}>
                            {t.title || t.name}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </Card>

              <Card title="配置">
                <Row label="启动时自动连接" desc="关掉之后只在你点「重新连接」时才拉起">
                  <Toggle
                    on={Boolean(params["mcp.autoStart"])}
                    onChange={(v) => saveParam("mcp.autoStart", v)}
                  />
                </Row>
                <ParamRows
                  items={schema.filter((i) => i.group === "mcp" && i.key === "mcp.servers")}
                  values={params}
                  onChange={saveParam}
                />
                <div className="zc-empty">
                  每个工具的名字是 <code className="mcp-inline">mcp__服务器__工具</code>；
                  MCP 调用默认按高风险走审批，可以在配置里给某个服务器加 <code className="mcp-inline">"risk": 1</code> 降级。
                </div>
              </Card>
            </>
          )}

          {section === "hooks" && (
            <>
              <Card title="Hooks 钩子">
                <Row
                  label="状态"
                  desc="配置写在 data/hooks.json（全局）与工作区 .c4e/hooks.json（项目）"
                >
                  <span className={`zc-badge${hookState?.enabled ? " ok" : ""}`}>
                    {hookState ? (hookState.enabled ? "已启用" : "未启用") : "读取中…"}
                  </span>
                </Row>
                <div className="zc-empty">
                  在 <code className="mcp-inline">SessionStart / UserPromptSubmit / PreToolUse / PostToolUse / Stop</code>{" "}
                  五个节点执行你配置的命令。PreToolUse 可以用退出码 2 或 stdout JSON 阻断工具调用；
                  其余 hook 的附加上下文会注入本轮提示。默认关闭，且项目级 hook 必须先审阅信任。
                </div>
                {hookState?.sources.map((s) => (
                  <div className="mcp-row" key={s.path}>
                    <div className="mcp-head">
                      <span className={`mcp-dot ${s.exists ? "ready" : "error"}`} />
                      <span className="mcp-name">{s.source === "user" ? "全局" : "项目工作区"}</span>
                      <span className="zc-muted">{s.exists ? `${s.count ?? 0} 条声明` : "没有配置文件"}</span>
                    </div>
                    <div className="mcp-target" title={s.path}>{s.path}</div>
                    {s.error && <div className="mcp-error">{s.error}</div>}
                  </div>
                ))}
              </Card>

              {Boolean(hookState?.pending.length) && (
                <Card title="待审阅的项目 Hook">
                  <div className="zc-empty">
                    项目里的 hook 来自工作区文件，默认不会执行。逐条审阅命令后点「信任」；
                    声明一改 digest 就变，需要重新批准。
                  </div>
                  {hookState?.pending.map((h) => (
                    <div className="mcp-row" key={h.digest}>
                      <div className="mcp-head">
                        <span className="mcp-name">{h.event}</span>
                        <span className="zc-muted">{h.matcher || "全部工具"}</span>
                        <button
                          className="zc-btn primary"
                          disabled={hookBusy === h.digest}
                          onClick={() => void hookTrust(h.digest, true)}
                        >
                          {hookBusy === h.digest ? "处理中…" : "信任"}
                        </button>
                      </div>
                      <code className="mcp-target">{h.command}</code>
                      <div className="mcp-target">digest: {h.digest.slice(0, 16)}…</div>
                    </div>
                  ))}
                </Card>
              )}

              <Card title="已信任">
                {!hookState?.granted.length ? (
                  <div className="zc-empty">还没有信任任何项目 hook。</div>
                ) : (
                  hookState.granted.map((g) => (
                    <div className="mcp-row" key={g.digest}>
                      <div className="mcp-head">
                        <span className="mcp-name">{g.event}</span>
                        <span className="mcp-target">{g.matcher || "全部"}</span>
                        <button
                          className="zc-btn"
                          disabled={hookBusy === g.digest}
                          onClick={() => void hookTrust(g.digest, false)}
                        >
                          {hookBusy === g.digest ? "处理中…" : "撤销"}
                        </button>
                      </div>
                      <code className="mcp-target">{g.command}</code>
                    </div>
                  ))
                )}
              </Card>
            </>
          )}

          {section === "shortcuts" && (
            <Card title="键盘快捷键">
              <Row label="命令中心 / 搜索" desc="打开全局搜索（任务、消息、文件、网页）"><kbd className="zc-kbd">Ctrl K</kbd></Row>
              <Row label="新建任务" desc="在当前分组里新建"><kbd className="zc-kbd">Ctrl N</kbd></Row>
              <Row label="发送 / 换行" desc="输入框内"><kbd className="zc-kbd">Enter</kbd> / <kbd className="zc-kbd">Shift Enter</kbd></Row>
              <Row label="重新生成" desc="最后一条回复下方"><kbd className="zc-kbd">悬停可见</kbd></Row>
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

      {/* XWiki 悬浮窗：iframe 直接嵌 Wiki 页面（用户 2026-12-02 定：设置里点开，
          不单独做全屏视图）。服务器若设了 X-Frame-Options 会白屏，兜底按钮在分区里。 */}
      {wikiWin && xw.baseUrl.trim() && (
        <FloatWindow
          title="XWiki"
          subtitle={xw.baseUrl.trim()}
          storageKey="c4e.win.xwiki"
          onClose={() => setWikiWin(false)}
        >
          <iframe
            src={xw.baseUrl.trim()}
            className="lib-iframe"
            title="XWiki"
            referrerPolicy="no-referrer"
          />
        </FloatWindow>
      )}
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
      {/* 恒渲染占位槽：宽度由 CSS 固定，有单位/无单位两种行才对得齐 */}
      <span className="param-unit">{item.unit ?? ""}</span>
    </div>
  );
}
