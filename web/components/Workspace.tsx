"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { UIMessage } from "ai";
import { API_BASE, API_URL } from "./api";
import type { ContextInfo, ToolSpec } from "./api";
import GraphView from "./GraphView";
import LibraryView from "./LibraryView";
import Sidebar from "./Sidebar";
import ChatView from "./ChatView";
import TracePanel, { type SideTab } from "./TracePanel";
import FileModal from "./FileModal";
import SettingsPage from "./SettingsPage";
import SearchPalette from "./SearchPalette";
import DraftGroupPicker from "./DraftGroupPicker";
import MemoryQuick from "./MemoryQuick";
import AuthDialog, { type AuthMode, type AuthState } from "./AuthDialog";
import { applyTheme, loadSettings, DEFAULT_SETTINGS } from "./settings";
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

/** 工作台：264px 侧栏（分组树）+ 主区（头部 / 对话 / 右侧面板） */
export default function Workspace() {
  const [openFile, setOpenFile] = useState<{ path: string; root: string } | null>(null);
  /** 账户：默认不强制登录，只有 `auth.required` 打开且未登录时才整页拦住 */
  const [acct, setAcct] = useState<AuthState | null>(null);
  const [authOpen, setAuthOpen] = useState(false);
  const [authMode, setAuthMode] = useState<AuthMode>("login");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsSection, setSettingsSection] = useState<string | undefined>();
  const [collapsed, setCollapsed] = useState(false);
  const [sidePaneOpen, setSidePaneOpen] = useState(true);
  const [sideTab, setSideTab] = useState<SideTab>("产物");
  const [searchOpen, setSearchOpen] = useState(false);
  const [graphOpen, setGraphOpen] = useState(false);
  const [libOpen, setLibOpen] = useState(false);
  /** 草稿页选中的落点分组：只记意图，首条消息才落会话 */
  const [draftGroupId, setDraftGroupId] = useState<string | null>(null);
  /** 建会话后要自动发出的首条消息（草稿 → 会话的交接） */
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);
  /** 草稿页选的权限预设：建会话后写进会话策略 */
  const [draftPerm, setDraftPerm] = useState<{ mode: "read-only" | "workspace-write" | "danger-full-access"; approval: "ask" | "never" } | null>(null);
  const [toast, setToast] = useState("");
  const [status, setStatus] = useState<Status>({});
  const [history, setHistory] = useState<{ id: string; messages: UIMessage[] } | null>(null);
  const [toolSpecs, setToolSpecs] = useState<ToolSpec[]>([]);
  const [ctxInfo, setCtxInfo] = useState<ContextInfo | null>(null);
  /** 左侧栏钉住的栏目（设置里改，这里只消费）：localStorage 先点亮，服务端为准 */
  const [navPinned, setNavPinned] = useState<string[]>(DEFAULT_SETTINGS.navPinned);
  /** 产物面板的重取信号：一轮结束后递增 */
  const [paneRefresh, setPaneRefresh] = useState(0);
  /** 历史重载版本：断线重同步时靠它让 ChatView 重新挂载 */
  const [histVersion, setHistVersion] = useState(0);

  const {
    sessions, archived, groups, root, activeId, activeSession, activeGroup, ready,
    create, createGroup, updateGroup, removeGroup, activate, clearActive, rename, pin,
    archive, remove, restore, touch, refresh, timeLabel, moveToGroup, offline,
  } = useSessions();

  const defaultGroupId = useMemo(
    () => groups.find((g) => g.name === "默认分组")?.id ?? groups[0]?.id ?? null,
    [groups],
  );
  // 第一次拿到分组列表时把默认值填上（用户随后手动选的不会被覆盖）
  useEffect(() => {
    if (!draftGroupId && defaultGroupId) setDraftGroupId(defaultGroupId);
  }, [defaultGroupId, draftGroupId]);

  const draftGroup = groups.find((g) => g.id === draftGroupId) || null;
  /** 没有活动任务就是"草稿页"：直接给欢迎页，不再要求先选分组 */
  const draftMode = !activeId;

  // 全局快捷键必须注册在这里而不是 Sidebar：侧栏收起时 Sidebar 会被卸载，
  // 之前 Ctrl+N / Ctrl+K 会跟着失效（用户收起侧栏后快捷键全部没反应的根因）。
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "n") {
        e.preventDefault();
        startNewTask();
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearchOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // startNewTask 只读 ref 级状态，不需要重挂监听
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    // 先用本地缓存点亮界面（无闪烁），再用服务端设置校正
    const s = loadSettings();
    applyTheme(s);
    setNavPinned(Array.isArray(s.navPinned) ? s.navPinned : DEFAULT_SETTINGS.navPinned);
    fetch(API_URL.settings, { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { settings?: Record<string, unknown> }) => {
        const remote = d.settings || {};
        if (Object.keys(remote).length === 0) return;
        const merged = { ...s, ...(remote as Partial<typeof s>) };
        localStorage.setItem("c4e.settings.v1", JSON.stringify(merged));
        applyTheme(merged);
        // 服务端才是真相：换设备/重装后左侧栏跟着回来
        if (Array.isArray(merged.navPinned)) setNavPinned(merged.navPinned);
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

  /**
   * 设置页改了「侧边栏」要立刻反映到左侧栏，不能等刷新。
   * SettingsPage 的 patch() 广播 c4e-settings-changed（ChatView 的显示开关也吃这条），
   * 这里只取 navPinned，别把主题之类重复应用到 DOM 上。
   */
  useEffect(() => {
    const onChanged = (e: Event) => {
      const detail = (e as CustomEvent<{ navPinned?: unknown }>).detail;
      const next = Array.isArray(detail?.navPinned) ? detail!.navPinned as string[] : null;
      if (next) setNavPinned(next);
      else setNavPinned(loadSettings().navPinned ?? DEFAULT_SETTINGS.navPinned);
    };
    window.addEventListener("c4e-settings-changed", onChanged);
    return () => window.removeEventListener("c4e-settings-changed", onChanged);
  }, []);

  const loadAuth = useCallback(async () => {
    try {
      const d = await fetch(`${API_BASE}/auth/state`, { cache: "no-store" }).then((r) => r.json());
      setAcct(d as AuthState);
    } catch {
      setAcct(null);
    }
  }, []);

  useEffect(() => {
    void loadAuth();
  }, [loadAuth]);

  const logout = useCallback(async () => {
    try {
      await fetch(`${API_BASE}/auth/logout`, { method: "POST" });
    } catch { /* 网络断了也要把界面切到未登录，令牌在服务端已失效或下次登录会覆盖 */ }
    await loadAuth();
  }, [loadAuth]);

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

  /**
   * 新建任务 = 回到草稿页（主流：WorkBuddy / Cursor 点"新对话"就是一块空白画布）。
   *
   * 刻意不做的事：不建会话、不弹"先选分组"的模态框、不写空会话记录。
   * 会话在首条消息发出时才落盘（createFromDraft），所以侧栏不会堆一串空任务。
   * 同时收起两侧栏，把注意力留给输入框；分组用顶栏那颗药丸换。
   */
  function startNewTask(groupId?: string) {
    setDraftGroupId(groupId || draftGroupId || defaultGroupId);
    setPendingPrompt(null);
    clearActive();
    setCollapsed(true);
    setSidePaneOpen(false);
    setSearchOpen(false);
  }

  /** 首条消息：先建会话（落进选中的分组），再把原文交给 ChatView 自动发送 */
  async function createFromDraft(text: string) {
    const gid = draftGroupId || defaultGroupId || "";
    try {
      const id = await create(gid, text.slice(0, 40));
      setPendingPrompt(text);
      if (draftPerm) {
        // 草稿页选过权限：会话一建好就把选择落到会话策略，否则那颗药丸白点了
        await fetch(API_URL.permissionsSave, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ sessionId: id, ...draftPerm }),
        }).catch(() => {});
      }
    } catch (e) {
      showToast(`新建任务失败：${(e as Error).message}`);
    }
  }

  const title = activeSession?.title || "新任务";
  /** 文件面板的取数根：当前任务所属分组的目录；草稿页用选中的分组，
   *  不再暴露 workspace 根——根是所有分组的父目录，会看到别的分组的文件 */
  const fileRoot = activeGroup?.path || draftGroup?.path
    || groups.find((g) => g.name === "默认分组")?.path
    || root;
  const memoryGroupId = activeGroup?.id || draftGroupId;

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

  /**
   * 左侧「记忆」等入口：一律进对应的设置页（2026-12-01 用户要求）。
   * 之前记忆点开是右侧面板的简版，和设置里的完整三层编辑器是两套界面
   * （改一半还得换地方接着改），统一到设置里只留一套。
   */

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
      {/* 侧栏折叠按钮：之前用的是 ⟨ ⟩ 排版符号，16px 下细得像一道划痕，
          用户反馈"左上角堆着个看不懂的东西"。换成统一 Icon + 悬停底色，
          形状与右侧面板按钮一致，一眼能看出是"把栏收起来/放出来" */}
      <button
        className={`rail-toggle${collapsed ? " collapsed" : ""}`}
        onClick={() => setCollapsed((v) => !v)}
        title={collapsed ? "展开侧栏" : "收起侧栏"}
        aria-label={collapsed ? "展开侧栏" : "收起侧栏"}
      >
        <Icon name={collapsed ? "chevronRight" : "chevronLeft"} size={15} />
      </button>

      {!collapsed && (
        <Sidebar
          sessions={sessions}
          archived={archived}
          groups={groups}
          activeId={activeId}
          timeLabel={timeLabel}
          onActivate={activate}
          onNewTask={() => startNewTask()}
          onNewTaskInGroup={(groupId) => startNewTask(groupId)}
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
          onOpenSearch={() => setSearchOpen(true)}
          onOpenGraph={() => setGraphOpen(true)}
          onOpenLibrary={() => setLibOpen(true)}
          navPinned={navPinned}
          me={acct?.me ?? null}
          onAuth={(m) => { setAuthMode(m); setAuthOpen(true); }}
          offline={offline}
          onRetry={() => { void refresh().catch(() => {}); }}
          ready={ready}
        />
      )}

      <div className="main-col">
        <header className="ws-header">
          <div className="ws-head-left">
            <h1 title={title}>{title}</h1>
            {draftMode ? (
              <DraftGroupPicker
                groups={groups}
                value={draftGroupId}
                onChange={setDraftGroupId}
                onCreate={createGroup}
                onToast={showToast}
              />
            ) : (
              <span className={`ws-project${activeGroup ? "" : " muted"}`} title={activeGroup?.path}>
                {activeGroup && <Icon name="folder" size={12} />}
                {projectLabel}
              </span>
            )}
          </div>
          <div className="ws-head-right">
            <button className="icon-btn" title="搜索（Ctrl+K）" onClick={() => setSearchOpen(true)}>
              {HEAD_ICON.search}
            </button>
            <button
              className={`icon-btn panel-btn${sidePaneOpen ? " on" : ""}`}
              title={sidePaneOpen ? "收起右侧面板" : "展开右侧面板（产物 / 文件 / 记忆）"}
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
            {!ready ? (
              <div className="conv-loading" />
            ) : activeId && history?.id === activeId ? (
              <ChatView
                key={`${activeId}-${histVersion}`}
                id={activeId}
                model={status.model}
                initialMessages={history.messages}
                initialPrompt={pendingPrompt ?? undefined}
                onPromptConsumed={() => setPendingPrompt(null)}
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
              <ChatView
                key="draft"
                id=""
                draft
                onDraftSend={createFromDraft}
                onDraftPerm={(mode, approval) => setDraftPerm({ mode, approval })}
                model={status.model}
                initialMessages={[]}
                toolSpecs={toolSpecs}
                context={null}
                onOpenContext={() => openSettings("context")}
                onOpenFile={(path) => setOpenFile({ path, root: fileRoot })}
                fileRoot={fileRoot}
              />
            )}
          </div>

          {sidePaneOpen && (
            <aside className="side-pane">
              <TracePanel
                sessionId={activeId || undefined}
                root={fileRoot}
                refreshKey={paneRefresh}
                tab={sideTab}
                onTab={setSideTab}
                onOpenFile={(path) => setOpenFile({ path, root: fileRoot })}
                memory={
                  <MemoryQuick
                    activeId={activeId}
                    groupId={memoryGroupId}
                    onOpenSettings={() => openSettings("memory")}
                    onToast={showToast}
                  />
                }
              />
            </aside>
          )}
        </div>
      </div>

      <AuthDialog
        open={authOpen || Boolean(acct?.required && !acct?.me)}
        mode={authMode}
        state={acct}
        onMode={setAuthMode}
        onClose={() => setAuthOpen(false)}
        onDone={(d) => setAcct(d)}
        onLogout={logout}
        gate={Boolean(acct?.required && !acct?.me)}
      />
      <FileModal
        path={openFile?.path || null}
        root={openFile?.root}
        onClose={() => setOpenFile(null)}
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
        onNew={() => startNewTask()}
      />
      <GraphView
        open={graphOpen}
        onClose={() => setGraphOpen(false)}
        onToast={showToast}
      />
      <LibraryView
        open={libOpen}
        onClose={() => setLibOpen(false)}
        onToast={showToast}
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
