"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { UIMessage } from "ai";
import { API_BASE, API_URL } from "./api";
import type { ContextInfo, ToolSpec } from "./api";
import Sidebar from "./Sidebar";
import ChatView from "./ChatView";
import TracePanel from "./TracePanel";
import FileModal from "./FileModal";
import SettingsPage from "./SettingsPage";
import SearchPalette from "./SearchPalette";
import NewTaskDialog from "./NewTaskDialog";
import { loadSettings } from "./settings";
import { useSessions } from "./useSessions";
import type { GroupMeta } from "./useSessions";
import { Icon } from "./icons";

type Status = {
  model?: string;
  ready?: boolean;
  storage?: string;
  tools?: string[];
  usage?: Record<string, number>;
};

const S = (d: string) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}
    strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d={d} />
  </svg>
);

const HEAD_ICON = {
  search: S("M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM21 21l-4.3-4.3"),
  panel: S("M4 4h16v16H4zM14 4v16"),
  gear: S("M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM19.4 13a7.6 7.6 0 0 0 0-2l2-1.5-2-3.4-2.4.9a7.7 7.7 0 0 0-1.7-1L15 3h-4l-.3 2.5a7.7 7.7 0 0 0-1.7 1L6.6 5.6l-2 3.4L6.6 11a7.6 7.6 0 0 0 0 2l-2 1.5 2 3.4 2.4-.9c.5.4 1.1.8 1.7 1L11 21h4l.3-2.5c.6-.2 1.2-.6 1.7-1l2.4.9 2-3.4Z"),
};

/** 工作台：264px 侧栏（分组树）+ 主区（头部 / 对话 / 产物面板 / 终端） */
export default function Workspace() {
  const [openFile, setOpenFile] = useState<{ path: string; root: string } | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsSection, setSettingsSection] = useState<string | undefined>();
  const [collapsed, setCollapsed] = useState(false);
  const [sidePaneOpen, setSidePaneOpen] = useState(true);
  const [searchOpen, setSearchOpen] = useState(false);
  const [newTaskOpen, setNewTaskOpen] = useState(false);
  const [toast, setToast] = useState("");
  const [status, setStatus] = useState<Status>({});
  const [history, setHistory] = useState<{ id: string; messages: UIMessage[] } | null>(null);
  const [toolSpecs, setToolSpecs] = useState<ToolSpec[]>([]);
  const [ctxInfo, setCtxInfo] = useState<ContextInfo | null>(null);
  /** 产物面板的重取信号：一轮结束后递增 */
  const [paneRefresh, setPaneRefresh] = useState(0);
  /** 历史重载版本：断线重同步时靠它让 ChatView 重新挂载 */
  const [histVersion, setHistVersion] = useState(0);

  const {
    sessions, archived, groups, root, activeId, activeSession, activeGroup,
    create, createGroup, updateGroup, removeGroup, activate, rename, pin,
    archive, remove, restore, touch, refresh, timeLabel, moveToGroup, offline,
  } = useSessions();

  // 全局快捷键必须注册在这里而不是 Sidebar：侧栏收起时 Sidebar 会被卸载，
  // 之前 Ctrl+N / Ctrl+K 会跟着失效（用户收起侧栏后快捷键全部没反应的根因）。
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "n") {
        e.preventDefault();
        setSearchOpen(false);
        setNewTaskOpen(true);
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setNewTaskOpen(false);
        setSearchOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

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

    // 状态也要重试：后端重启期间打开页面，徽标不该永久停在"离线"
    const loadStatus = (attempt = 0) => {
      fetch(API_URL.status)
        .then((r) => r.json())
        .then(setStatus)
        .catch(() => {
          if (attempt < 4) window.setTimeout(() => loadStatus(attempt + 1), 1200 * (attempt + 1));
        });
    };
    loadStatus();
    // 工具注册表：卡片按 intent 渲染，前端不再维护"工具名 → 中文名"的表
    fetch(API_URL.tools, { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { tools?: ToolSpec[] }) => setToolSpecs(d.tools ?? []))
      .catch(() => {});
  }, []);

  const refreshContext = useCallback(async (sid: string) => {
    if (!sid) {
      setCtxInfo(null);
      return;
    }
    try {
      const d = await fetch(API_URL.context(sid), { cache: "no-store" }).then((r) => r.json());
      setCtxInfo(d as ContextInfo);
    } catch {
      setCtxInfo(null);
    }
  }, []);

  // 切任务时从后端取历史：刷新后工具过程、结论都还在，不是只剩空壳。
  // 历史是事件日志的投影（GET /messages），lastSeq 是续传锚点。
  useEffect(() => {
    if (!activeId) {
      setHistory(null);
      setCtxInfo(null);
      return;
    }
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
    void refreshContext(activeId);
    return () => {
      alive = false;
    };
  }, [activeId, refreshContext]);

  /** 断线重同步：流断了，但服务端事件日志里这一轮已经落了一部分，重挂即可看到 */
  function resyncProgress() {
    if (!activeId) return;
    setHistVersion((v) => v + 1);
    setPaneRefresh((v) => v + 1);
    void refreshContext(activeId);
    showToast("已同步服务端进度");
  }

  const title = activeSession?.title || "新任务";
  /** 文件面板的取数根：当前任务所属分组的目录；没有任务时回落默认分组，
   *  不再暴露 workspace 根——根是所有分组的父目录，会看到别的分组的文件 */
  const fileRoot = activeGroup?.path
    || groups.find((g) => g.name === "默认分组")?.path
    || root;

  /** 头部只放分组名（完整路径在产物面板顶部和 tooltip 里），避免顶栏被长路径挤满 */
  const projectLabel = useMemo(() => {
    if (!activeGroup) return "未分组";
    return activeGroup.name;
  }, [activeGroup]);

  function showToast(msg: string) {
    setToast(msg);
    window.setTimeout(() => setToast(""), 2400);
  }

  function openSettings(section?: string) {
    setSettingsSection(section);
    setSettingsOpen(true);
  }

  async function openGroupFolder(g: GroupMeta) {
    try {
      const d = await fetch(`${API_BASE}/groups/${g.id}/open`, { method: "POST" }).then((r) => r.json());
      if (d.ok) showToast(`已打开 ${g.path}`);
      else showToast(`文件夹：${g.path}`);
    } catch {
      showToast(`文件夹：${g.path}`);
    }
  }

  async function handleRemoveGroup(id: string) {
    const g = groups.find((x) => x.id === id);
    if (!g) return;
    const ok = window.confirm(
      `移除分组「${g.name}」？\n\n组内 ${g.taskCount} 个任务会移到「未分组」，磁盘上的文件夹和文件都不会删除。`,
    );
    if (!ok) return;
    const moved = await removeGroup(id);
    showToast(moved > 0 ? `分组已移除，${moved} 个任务移到未分组` : "分组已移除");
  }

  return (
    <div className={`app-shell${collapsed ? " rail-collapsed" : ""}`}>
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
          groups={groups}
          activeId={activeId}
          timeLabel={timeLabel}
          onActivate={activate}
          onNewTask={() => setNewTaskOpen(true)}
          onNewTaskInGroup={(groupId) => { void create(groupId).catch(() => setNewTaskOpen(true)); }}
          onRename={rename}
          onPin={pin}
          onArchive={async (id, value) => {
            if (!value) {
              await archive(id, false);
              showToast("已取消归档");
              return;
            }
            try {
              await archive(id, true);
              showToast("已归档");
            } catch (e) {
              // 服务端 409：这一轮还在生成。问清楚再动，不做静默归档。
              if (String(e).includes("409")) {
                if (!window.confirm("这一轮还在生成，归档会把它藏起来。现在归档？")) return;
                await archive(id, true, true);
                showToast("已归档");
              } else {
                showToast("归档失败，请稍后再试");
              }
            }
          }}
          onRestore={async (id) => { await restore(id); showToast("已恢复"); }}
          onDelete={async (id) => { await remove(id); showToast("任务已删除"); }}
          onGroupOpenFolder={openGroupFolder}
          onGroupRename={async (id, name) => { await updateGroup(id, { name }); showToast("分组已改名"); }}
          onGroupPin={async (id, pinned) => { await updateGroup(id, { pinned }); }}
          onGroupRemove={handleRemoveGroup}
          onMoveTask={async (taskId, groupId) => {
            const from = sessions.find((s) => s.id === taskId)?.groupId;
            if (from === groupId) return;
            await moveToGroup(taskId, groupId);
            const g = groups.find((x) => x.id === groupId);
            showToast(`已移到「${g?.name || "分组"}」`);
          }}
          onOpenSettings={openSettings}
          onOpenPlugins={() => openSettings("mcp")}
          onOpenSearch={() => setSearchOpen(true)}
          onToast={showToast}
          activeGroupId={activeGroup?.id || null}
          offline={offline}
          onRetry={() => { void refresh().catch(() => {}); }}
          ready={Boolean(status.ready)}
        />
      )}

      <div className="main-col">
        <header className="ws-header">
          <div className="ws-head-left">
            <h1 title={title}>{title}</h1>
            <span className={`ws-project${activeGroup ? "" : " muted"}`} title={activeGroup?.path}>
              {activeGroup && <Icon name="folder" size={12} />}
              {projectLabel}
            </span>
          </div>
          <div className="ws-head-right">
            <button className="icon-btn" title="搜索（Ctrl+K）" onClick={() => setSearchOpen(true)}>
              {HEAD_ICON.search}
            </button>
            <button
              className={`icon-btn panel-btn${sidePaneOpen ? " on" : ""}`}
              title={sidePaneOpen ? "收起产物面板" : "展开产物面板"}
              onClick={() => setSidePaneOpen((v) => !v)}
            >
              {HEAD_ICON.panel}
            </button>
            <button className="icon-btn" title="设置" onClick={() => openSettings()}>
              {HEAD_ICON.gear}
            </button>
          </div>
        </header>

        <div className="content-split">
          <div className="conv-pane">
            {activeId && history?.id === activeId ? (
              <ChatView
                key={`${activeId}-${histVersion}`}
                id={activeId}
                model={status.model}
                initialMessages={history.messages}
                toolSpecs={toolSpecs}
                context={ctxInfo}
                onOpenFile={(path) => setOpenFile({ path, root: fileRoot })}
                onFirstMessage={(text) => touch(activeId, text.slice(0, 40))}
                onOpenContext={() => openSettings("context")}
                onResync={resyncProgress}
                fileRoot={fileRoot}
                onTurnEnd={() => {
                  void refresh();
                  void refreshContext(activeId);
                  setPaneRefresh((v) => v + 1);
                }}
              />
            ) : activeId ? (
              <div className="conv-loading" />
            ) : (
              <div className="conv-standby">
                <img src="/c4e-logo-tight.png?v=2" alt="C4E" />
                <p>没有进行中的任务。新建任务时先给分组起名，产出文件会落在这个分组的文件夹里。</p>
                <button className="zc-btn primary" onClick={() => setNewTaskOpen(true)}>新建任务</button>
              </div>
            )}
          </div>

          {sidePaneOpen && (
            <aside className="side-pane">
              <TracePanel
                sessionId={activeId}
                root={fileRoot}
                refreshKey={paneRefresh}
                onOpenFile={(path) => setOpenFile({ path, root: fileRoot })}
              />
            </aside>
          )}
        </div>
      </div>

      <FileModal
        path={openFile?.path || null}
        root={openFile?.root}
        onClose={() => setOpenFile(null)}
      />
      <NewTaskDialog
        open={newTaskOpen}
        root={root}
        groups={groups}
        onClose={() => setNewTaskOpen(false)}
        onCreateGroup={createGroup}
        onCreateSession={(groupId) => create(groupId)}
      />
      <SearchPalette
        open={searchOpen}
        sessions={sessions}
        groups={groups}
        timeLabel={timeLabel}
        activeGroupId={activeGroup?.id || null}
        onClose={() => setSearchOpen(false)}
        onPick={(id) => { activate(id); setSearchOpen(false); }}
        onOpenFile={(path, root) => { setOpenFile({ path, root }); setSearchOpen(false); }}
        onNew={() => { setSearchOpen(false); setNewTaskOpen(true); }}
      />
      <SettingsPage
        open={settingsOpen}
        initial={settingsSection}
        onClose={() => setSettingsOpen(false)}
        onToast={showToast}
        status={status}
        groups={groups}
        sessions={sessions}
        activeSessionId={activeId}
      />
      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
