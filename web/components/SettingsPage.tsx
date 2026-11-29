"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { DEFAULT_SETTINGS, loadSettings, type Settings } from "./SettingsModal";
import { API_URL } from "./api";

export type SettingsSection =
  | "general" | "appearance" | "models" | "browser" | "computer" | "remote" | "shortcuts"
  | "personalization" | "behavior" | "memory" | "subagents" | "plugins" | "mcp" | "skills" | "commands" | "hooks"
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
  { id: "memory", label: "记忆", icon: "◈", desc: "工作区记忆与归档", group: "Agent 能力" },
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
  status?: { model?: string; ready?: boolean; storage?: string; tools?: string[]; usage?: Record<string, number> };
};

/** 设置页：全屏覆盖、左侧 264px 三组导航、右侧卡片行（对齐 ZCode settings-sidebar-layout.md） */
export default function SettingsPage({ open, initial, onClose, onToast, status }: Props) {
  const [s, setS] = useState<Ext>(DEFAULTS);
  const [section, setSection] = useState<SettingsSection>("general");
  const [q, setQ] = useState("");
  const [recent, setRecent] = useState<SettingsSection[]>([]);
  const contentRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    setS(loadExt());
    const target = (initial as SettingsSection) || "general";
    if (SETTINGS_ITEMS.some((i) => i.id === target)) setSection(target);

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

  const groups = ["基础设置", "Agent 能力", "数据与统计"];
  const current = SETTINGS_ITEMS.find((i) => i.id === section);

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
            groups.map((g) => (
              <div key={g} className="sn-group">
                <div className="sn-group-title">{g}</div>
                {SETTINGS_ITEMS.filter((i) => i.group === g).map((i) => (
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
            <Card title="模型供应商">
              <Row label="DeepSeek" desc="OpenAI 兼容接口 · 当前默认">
                <span className={`zc-badge${status?.ready ? " ok" : ""}`}>{status?.ready ? "已连接" : "未配置密钥"}</span>
              </Row>
              <Row label="默认模型" desc="新任务使用的模型">
                <select className="zc-select" value={s.model} onChange={(e) => patch({ model: e.target.value })}>
                  <option value="deepseek-chat">deepseek-chat</option>
                  <option value="deepseek-reasoner">deepseek-reasoner</option>
                </select>
              </Row>
              <Row label="上下文窗口" desc="超出后触发压缩">
                <span className="zc-muted">128K</span>
              </Row>
              <Row label="添加供应商" desc="OpenAI 兼容 / Anthropic 兼容">
                <button className="zc-btn" onClick={() => onToast("供应商表单待接入")}>添加</button>
              </Row>
            </Card>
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
              <Row label="权限模式" desc="全量放行或每次确认">
                <Segmented value={s.permission} options={[["ask", "逐次确认"], ["full", "全量放行"]]} onChange={(v) => patch({ permission: v as "full" | "ask" })} />
              </Row>
            </Card>
          )}

          {section === "memory" && (
            <Card title="记忆">
              <Row label="启用记忆" desc="从历史会话提取长期记忆">
                <Toggle on={s.memory} onChange={(v) => patch({ memory: v })} />
              </Row>
              <Row label="记忆文件" desc="工作区级 MEMORY.md">
                <code className="zc-code">.workbuddy/memory/</code>
              </Row>
              <Row label="归档" desc="清理过期的每日日志">
                <button className="zc-btn" onClick={() => onToast("归档任务待接入")}>立即归档</button>
              </Row>
            </Card>
          )}

          {section === "subagents" && (
            <Card title="子智能体">
              <Row label="启用子智能体" desc="允许主 Agent 派生并行子任务">
                <Toggle on={s.subagents} onChange={(v) => patch({ subagents: v })} />
              </Row>
              <Row label="默认模型" desc="子智能体继承主模型">
                <span className="zc-muted">{s.model}</span>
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
