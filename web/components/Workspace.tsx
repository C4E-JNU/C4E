"use client";

import { useEffect, useMemo, useState } from "react";
import type { UIMessage } from "ai";
import { API_URL } from "./api";
import Sidebar from "./Sidebar";
import ChatView from "./ChatView";
import TracePanel from "./TracePanel";
import FileModal from "./FileModal";
import SettingsPage from "./SettingsPage";
import SearchPalette from "./SearchPalette";
import AutomationPage from "./AutomationPage";
import { loadSettings } from "./SettingsModal";
import { useSessions } from "./useSessions";

type Props = { onBack?: () => void };
type Status = {
  model?: string;
  ready?: boolean;
  storage?: string;
  tools?: string[];
  usage?: Record<string, number>;
};

/** 工作台：264px 侧栏 + 主区（头部 / 对话 / 产物面板 / 终端），对齐本机 ZCode 实测布局 */
export default function Workspace({ onBack }: Props) {
  void onBack;
  const [openFile, setOpenFile] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsSection, setSettingsSection] = useState<string | undefined>();
  const [collapsed, setCollapsed] = useState(false);
  const [terminalOpen, setTerminalOpen] = useState(false);
  const [sidePaneOpen, setSidePaneOpen] = useState(true);
  const [searchOpen, setSearchOpen] = useState(false);
  const [automationOpen, setAutomationOpen] = useState(false);
  const [toast, setToast] = useState("");
  const [status, setStatus] = useState<Status>({});
  const [history, setHistory] = useState<{ id: string; messages: UIMessage[] } | null>(null);

  const {
    sessions, archived, activeId, create, activate, rename, pin, archive,
    remove, restore, touch, refresh, timeLabel,
  } = useSessions();

  useEffect(() => {
    // 先用本地缓存点亮界面（无闪烁），再用服务端设置校正
    const s = loadSettings();
    document.documentElement.setAttribute("data-theme", s.theme);
    document.documentElement.style.setProperty("--font-scale", String(s.fontScale));

    fetch(API_URL.settings, { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { settings?: Record<string, unknown> }) => {
        const remote = d.settings || {};
        if (Object.keys(remote).length === 0) return;
        const merged = { ...s, ...(remote as Partial<typeof s>) };
        localStorage.setItem("c4e.settings.v1", JSON.stringify(merged));
        document.documentElement.setAttribute("data-theme", merged.theme);
        document.documentElement.style.setProperty("--font-scale", String(merged.fontScale));
      })
      .catch(() => {});

    fetch(API_URL.status).then((r) => r.json()).then(setStatus).catch(() => setStatus({}));
  }, []);

  // 切任务时从后端取历史：刷新后工具过程、结论都还在，不是只剩空壳
  useEffect(() => {
    if (!activeId) return;
    let alive = true;
    setHistory(null);
    fetch(API_URL.messages(activeId), { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { messages?: UIMessage[] }) => {
        if (alive) setHistory({ id: activeId, messages: d.messages ?? [] });
      })
      .catch(() => {
        if (alive) setHistory({ id: activeId, messages: [] });
      });
    return () => {
      alive = false;
    };
  }, [activeId]);

  const title = useMemo(() => {
    const all = [...sessions, ...archived];
    return all.find((s) => s.id === activeId)?.title || "新任务";
  }, [sessions, archived, activeId]);

  function showToast(msg: string) {
    setToast(msg);
    window.setTimeout(() => setToast(""), 2200);
  }

  function openSettings(section?: string) {
    setSettingsSection(section);
    setSettingsOpen(true);
  }

  return (
    <div className="app-shell" aria-hidden={settingsOpen || automationOpen || undefined}>
      <button
        className={`rail-toggle${collapsed ? " collapsed" : ""}`}
        onClick={() => setCollapsed((v) => !v)}
        title={collapsed ? "展开侧栏" : "收起侧栏"}
      >
        <span>{collapsed ? "⟩" : "⟨"}</span>
      </button>

      {!collapsed && (
        <Sidebar
          sessions={sessions}
          archived={archived}
          activeId={activeId}
          timeLabel={timeLabel}
          onActivate={activate}
          onNewSession={() => {
            // 当前就是一个还没说话的新任务：不重复建空会话（ZCode 同样是复用空任务）
            const empty = history?.id === activeId && history.messages.length === 0;
            if (empty && title === "新任务") return;
            void create();
          }}
          onRename={rename}
          onPin={pin}
          onArchive={async (id, value) => { await archive(id, value); showToast(value ? "已归档" : "已取消归档"); }}
          onRestore={async (id) => { await restore(id); showToast("已恢复"); }}
          onDelete={async (id) => { await remove(id); showToast("任务已删除"); }}
          onOpenSettings={openSettings}
          onOpenAutomations={() => setAutomationOpen(true)}
          onOpenPlugins={() => openSettings("plugins")}
          onOpenSearch={() => setSearchOpen(true)}
          ready={Boolean(status.ready)}
        />
      )}

      <div className="main-col">
        <header className="ws-header">
          <div className="ws-head-left">
            <h1 title={title}>{title}</h1>
            <span className="ws-project">C4E Agent / 本地工作区</span>
          </div>
          <div className="ws-head-right">
            <button className="icon-btn" title="搜索（Ctrl+K）" onClick={() => setSearchOpen(true)}>⌕</button>
            <button
              className={`icon-btn${sidePaneOpen ? " on" : ""}`}
              title="产物面板"
              onClick={() => setSidePaneOpen((v) => !v)}
            >◫</button>
            <button
              className={`icon-btn${terminalOpen ? " on" : ""}`}
              title="终端"
              onClick={() => setTerminalOpen((v) => !v)}
            >▤</button>
            <button className="icon-btn" title="设置" onClick={() => openSettings()}>⚙</button>
          </div>
        </header>

        <div className="content-split">
          <div className="conv-pane">
            {activeId && history?.id === activeId ? (
              <ChatView
                key={activeId}
                id={activeId}
                model={status.model}
                initialMessages={history.messages}
                onOpenFile={setOpenFile}
                onFirstMessage={(text) => touch(activeId, text.slice(0, 40))}
                onTurnEnd={() => { void refresh(); }}
              />
            ) : (
              <div className="conv-loading" />
            )}
          </div>

          {sidePaneOpen && (
            <aside className="side-pane">
              <TracePanel
                sessionId={activeId}
                onOpenFile={setOpenFile}
                onToast={showToast}
              />
            </aside>
          )}
        </div>

        {terminalOpen && (
          <section className="terminal-dock">
            <div className="td-head">
              <span className="td-tab on">终端</span>
              <span className="td-tab">输出</span>
              <button className="icon-btn td-x" onClick={() => setTerminalOpen(false)} title="关闭">×</button>
            </div>
            <div className="td-body">
              <code>$ workspace ready · {status.model || "deepseek-chat"}</code>
              <code className="td-dim">终端接入待实现（PTY / WebSocket）</code>
            </div>
          </section>
        )}
      </div>

      <FileModal path={openFile} onClose={() => setOpenFile(null)} />
      <SearchPalette
        open={searchOpen}
        sessions={sessions}
        timeLabel={timeLabel}
        onClose={() => setSearchOpen(false)}
        onPick={(id) => { activate(id); setSearchOpen(false); }}
        onNew={() => { create(); setSearchOpen(false); }}
      />
      <AutomationPage
        open={automationOpen}
        onClose={() => setAutomationOpen(false)}
        onToast={showToast}
        onRan={() => { void refresh(); }}
      />
      <SettingsPage
        open={settingsOpen}
        initial={settingsSection}
        onClose={() => setSettingsOpen(false)}
        onToast={showToast}
        status={status}
      />
      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
