"use client";

/**
 * 侧栏 = 分组树。
 *
 * 结构对照 WorkBuddy 截图：组头（文件夹图标 + 名称 + 任务数 + ＋/⋯），组内任务缩进；
 * 组头菜单四项：置顶 / 打开文件夹 / 编辑分组 / 移除分组。
 * 对照 ZCode：task_group 的「在分组中新建任务」「重命名分组」「取消分组」同一语义。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import type { GroupMeta, SessionMeta } from "./useSessions";
import type { Account } from "./AuthDialog";

type Props = {
  sessions: SessionMeta[];
  archived: SessionMeta[];
  groups: GroupMeta[];
  activeId: string;
  timeLabel: (ts: number) => string;
  onActivate: (id: string) => void;
  onNewTask: () => void;
  onNewTaskInGroup: (groupId: string) => void;
  onRename: (id: string, title: string) => void;
  onPin: (id: string, pinned: boolean) => void;
  onArchive: (id: string, archive: boolean) => void;
  onRestore: (id: string) => void;
  onDelete: (id: string) => void;
  onGroupOpenFolder: (group: GroupMeta) => void;
  onGroupRename: (id: string, name: string) => void;
  onGroupPin: (id: string, pinned: boolean) => void;
  onGroupRemove: (id: string) => void;
  /** 把任务拖到另一个分组（ZCode 的「拖动任务到此分组」） */
  onMoveTask: (taskId: string, groupId: string) => void;
  onOpenSettings: (section?: string) => void;
  onOpenPlugins: () => void;
  onOpenSearch: () => void;
  /** 三层记忆：打开右侧面板的「记忆」页（2026-12-01 用户要求挪到右侧栏） */
  onOpenMemory: () => void;
  /** 当前登录的账户（没登录就是 null）：右下角用户区展示与切换 */
  me?: Account | null;
  onAuth: (mode: "login" | "register" | "profile") => void;
  onLogout: () => void;
  /** 连不上后端：给出可操作提示而不是"还没有任务" */
  offline?: boolean;
  onRetry?: () => void;
  ready: boolean;
};

const S = (d: string) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}
    strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d={d} />
  </svg>
);

const ICON = {
  user: S("M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM4.5 20a7.5 7.5 0 0 1 15 0"),
  plusCircle: S("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 8v8M8 12h8"),
  plus: S("M12 5v14M5 12h14"),
  search: S("M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM21 21l-4.3-4.3"),
  automate: S("M4 7h9M4 12h13M4 17h7M19 5v4M17 7h4"),
  layers: S("M12 3 3 8l9 5 9-5-9-5ZM3 13l9 5 9-5M3 17l9 5 9-5"),
  plugins: S("M4 5h6v6H4zM14 5h6v6h-6zM4 15h6v4H4zM14 15h6v4h-6z"),
  folder: S("M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"),
  folderOpen: S("M3 8a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v1M3 8v9a2 2 0 0 0 2 2h12.5a2 2 0 0 0 1.9-1.4l1.5-5A1 1 0 0 0 20 11h-9l-2 3H4"),
  folderPlus: S("M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2ZM12 11v6M9 14h6"),
  clock: S("M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM12 7v5l3 2"),
  gear: S("M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM19.4 13a7.6 7.6 0 0 0 0-2l2-1.5-2-3.4-2.4.9a7.7 7.7 0 0 0-1.7-1L15 3h-4l-.3 2.5a7.7 7.7 0 0 0-1.7 1L6.6 5.6l-2 3.4L6.6 11a7.6 7.6 0 0 0 0 2l-2 1.5 2 3.4 2.4-.9c.5.4 1.1.8 1.7 1L11 21h4l.3-2.5c.6-.2 1.2-.6 1.7-1l2.4.9 2-3.4Z"),
  pin: S("M9 4h6l-1 6 4 3v2H6v-2l4-3-1-6ZM12 15v5"),
  pencil: S("M4 20h4l10-10-4-4L4 16v4ZM14 6l4 4"),
  trash: S("M4 7h16M9 7V5h6v2M6 7l1 13h10l1-13M10 11v5M14 11v5"),
  dots: S("M6 12h.01M12 12h.01M18 12h.01"),
  restore: S("M4 10a8 8 0 1 1 2.3 5.7M4 4v6h6"),
  chevron: S("M9 6l6 6-6 6"),
};

type MenuState =
  | { kind: "task"; id: string; x: number; y: number; pinned: boolean }
  | { kind: "group"; id: string; x: number; y: number; pinned: boolean }
  | null;

function bucketOf(ts: number): string {
  const now = new Date();
  const day = 86400000;
  const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  if (ts >= startToday) return "今天";
  if (ts >= startToday - day) return "昨天";
  if (ts >= startToday - 7 * day) return "最近 7 天";
  if (ts >= startToday - 30 * day) return "最近 30 天";
  return "更早";
}

export default function Sidebar({
  sessions, archived, groups, activeId, timeLabel, onActivate, onNewTask,
  onNewTaskInGroup, onRename, onPin, onArchive, onRestore, onDelete,
  onGroupOpenFolder, onGroupRename, onGroupPin, onGroupRemove, onMoveTask,
  onOpenSettings, onOpenPlugins, onOpenSearch, onOpenMemory, me, onAuth, onLogout,
  offline, onRetry, ready,
}: Props) {
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  /** 右下角账户菜单（个人信息 / 切换 / 退出） */
  const [accountOpen, setAccountOpen] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [editingGroup, setEditingGroup] = useState<string | null>(null);
  const [groupDraft, setGroupDraft] = useState("");
  const [visible, setVisible] = useState<Record<string, number>>({});
  const [menu, setMenu] = useState<MenuState>(null);
  const [archOpen, setArchOpen] = useState(false);
  const [orphanOpen, setOrphanOpen] = useState(true);
  const [dragOver, setDragOver] = useState<string | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // Ctrl+N / Ctrl+K 已上移到 Workspace：侧栏收起时本组件被卸载，
    // 快捷键注册在这里会一起失效。这里只管右键菜单的关闭。
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenu(null);
    };
    const onClick = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setMenu(null);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onClick);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onClick);
    };
  }, [onNewTask, onOpenSearch]);

  const pinnedTasks = useMemo(() => sessions.filter((s) => s.pinned), [sessions]);

  /** 分组 → 任务。未分组任务（被移出分组的历史数据）单独兜底展示 */
  const tree = useMemo(() => {
    const byGroup = new Map<string, SessionMeta[]>();
    const orphans: SessionMeta[] = [];
    for (const s of sessions) {
      if (s.pinned) continue;
      if (s.groupId && groups.some((g) => g.id === s.groupId)) {
        if (!byGroup.has(s.groupId)) byGroup.set(s.groupId, []);
        byGroup.get(s.groupId)!.push(s);
      } else {
        orphans.push(s);
      }
    }
    return {
      groups: groups.map((g) => ({
        group: g,
        items: (byGroup.get(g.id) || []).sort((a, b) => b.updated - a.updated),
      })),
      orphans: orphans.sort((a, b) => b.updated - a.updated),
    };
  }, [sessions, groups]);

  function commitRename(id: string) {
    if (draft.trim()) onRename(id, draft.trim());
    setEditing(null);
  }

  function commitGroupRename(id: string) {
    if (groupDraft.trim()) onGroupRename(id, groupDraft.trim());
    setEditingGroup(null);
  }

  function openTaskMenu(e: React.MouseEvent<HTMLButtonElement>, s: SessionMeta) {
    e.stopPropagation();
    const r = e.currentTarget.getBoundingClientRect();
    setMenu({ kind: "task", id: s.id, x: Math.max(8, r.right - 168), y: r.bottom + 4, pinned: s.pinned });
  }

  function openGroupMenu(e: React.MouseEvent<HTMLButtonElement>, g: GroupMeta) {
    e.stopPropagation();
    const r = e.currentTarget.getBoundingClientRect();
    setMenu({ kind: "group", id: g.id, x: Math.max(8, r.right - 168), y: r.bottom + 4, pinned: g.pinned });
  }

  function renderTask(s: SessionMeta) {
    return (
      <div
        key={s.id}
        className={`task-row${s.id === activeId ? " active" : ""}`}
        data-id={s.id}
        draggable
        onDragStart={(e) => {
          e.dataTransfer.setData("text/plain", s.id);
          e.dataTransfer.effectAllowed = "move";
        }}
        onClick={() => onActivate(s.id)}
        onContextMenu={(e) => {
          e.preventDefault();
          const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
          setMenu({ kind: "task", id: s.id, x: Math.max(8, r.right - 168), y: r.top + 18, pinned: s.pinned });
        }}
        title={s.title}
      >
        <span className={`task-state${s.running ? " running" : ""}`} />
        {s.pinned && <span className="task-pin">{ICON.pin}</span>}
        {editing === s.id ? (
          <input
            autoFocus
            className="task-title-input"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={() => commitRename(s.id)}
            onKeyDown={(e) => {
              if (e.key === "Enter") commitRename(s.id);
              if (e.key === "Escape") setEditing(null);
            }}
            onClick={(e) => e.stopPropagation()}
          />
        ) : (
          <span
            className="task-title"
            onDoubleClick={(e) => { e.stopPropagation(); setEditing(s.id); setDraft(s.title); }}
          >
            {s.title}
          </span>
        )}
        <span className="task-time">{timeLabel(s.updated)}</span>
        <span className="task-ops">
          <button title="更多" onClick={(e) => openTaskMenu(e, s)}>{ICON.dots}</button>
        </span>
      </div>
    );
  }

  function renderGroup(group: GroupMeta, items: SessionMeta[]) {
    const closed = collapsed[group.id];
    const n = visible[group.id] ?? 5;
    const shown = items.slice(0, n);
    const isActive = items.some((s) => s.id === activeId);

    return (
      <div key={group.id} className={`sb-gblock${isActive ? " active" : ""}`}>
        <div
          className={`sb-group${dragOver === group.id ? " drop" : ""}`}
          role="button"
          tabIndex={0}
          onClick={() => setCollapsed((p) => ({ ...p, [group.id]: !p[group.id] }))}
          onKeyDown={(e) => { if (e.key === "Enter") setCollapsed((p) => ({ ...p, [group.id]: !p[group.id] })); }}
          onDragOver={(e) => {
            if (!e.dataTransfer.types.includes("text/plain")) return;
            e.preventDefault();
            e.dataTransfer.dropEffect = "move";
            setDragOver(group.id);
          }}
          onDragLeave={() => setDragOver((cur) => (cur === group.id ? null : cur))}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(null);
            const taskId = e.dataTransfer.getData("text/plain");
            if (taskId) onMoveTask(taskId, group.id);
          }}
          title={group.path}
        >
          <span className={`g-chev${closed ? "" : " open"}`}>{ICON.chevron}</span>
          <span className="g-ico">{ICON.folder}</span>
          {editingGroup === group.id ? (
            <input
              autoFocus
              className="task-title-input g-input"
              value={groupDraft}
              onChange={(e) => setGroupDraft(e.target.value)}
              onBlur={() => commitGroupRename(group.id)}
              onKeyDown={(e) => {
                if (e.key === "Enter") commitGroupRename(group.id);
                if (e.key === "Escape") setEditingGroup(null);
              }}
              onClick={(e) => e.stopPropagation()}
            />
          ) : (
            <span
              className="g-name"
              onDoubleClick={(e) => {
                e.stopPropagation();
                setEditingGroup(group.id);
                setGroupDraft(group.name);
              }}
            >
              {group.pinned && <span className="g-pin">{ICON.pin}</span>}
              {group.name}
            </span>
          )}
          <span className="g-count">{items.length}</span>
          <span className="g-ops">
            <button title="在分组中新建任务" onClick={(e) => { e.stopPropagation(); onNewTaskInGroup(group.id); }}>
              {ICON.plus}
            </button>
            <button title="分组操作" onClick={(e) => openGroupMenu(e, group)}>{ICON.dots}</button>
          </span>
        </div>

        {!closed && (
          <>
            {shown.map(renderTask)}
            {items.length === 0 && (
              <button className="sb-group-empty" onClick={() => onNewTaskInGroup(group.id)}>
                还没有任务，点这里新建
              </button>
            )}
            {items.length > shown.length && (
              <button
                className="sb-more"
                onClick={() => setVisible((p) => ({ ...p, [group.id]: n + 5 }))}
              >
                显示更多
              </button>
            )}
          </>
        )}
      </div>
    );
  }

  return (
    <aside className="ws-sidebar">
      <div className="sb-head">
        <img src="/c4e-icon.png?v=2" alt="C4E" className="sb-logo" />
        <span className={`sb-badge${ready ? "" : " idle"}`} title={ready ? "内核在线" : "内核未连接"}>
          {ready ? "就绪" : "离线"}
        </span>
      </div>

      <div className="sb-quick">
        <button className="q-row" onClick={onNewTask}>
          <span className="q-ico">{ICON.plusCircle}</span>
          <span>新建任务</span>
          <kbd>Ctrl+N</kbd>
        </button>
        <button className="q-row" onClick={onOpenSearch}>
          <span className="q-ico">{ICON.search}</span>
          <span>搜索</span>
          <kbd>Ctrl+K</kbd>
        </button>
        <button className="q-row" onClick={() => onOpenSettings("automations")}>
          <span className="q-ico">{ICON.automate}</span>
          <span>自动化</span>
        </button>
        <button className="q-row" onClick={onOpenPlugins}>
          <span className="q-ico">{ICON.plugins}</span>
          <span>插件与 MCP</span>
        </button>
        <button
          className="q-row"
          onClick={onOpenMemory}
          title="三层记忆：全局 / 组内 / 会话，在右侧面板读写"
        >
          <span className="q-ico">{ICON.layers}</span>
          <span>记忆</span>
        </button>
      </div>

      <div className="sb-scroll">
        {offline && sessions.length === 0 && (
          <div className="sb-empty">
            连不上内核
            <small className="sb-empty-sub">后端可能正在重启，或没启动。</small>
            <button className="sb-empty-btn" onClick={onRetry}>重试连接</button>
          </div>
        )}

        {!offline && sessions.length === 0 && archived.length === 0 && (
          <div className="sb-empty">
            还没有任务
            <button className="sb-empty-btn" onClick={onNewTask}>新建任务</button>
          </div>
        )}

        {pinnedTasks.length > 0 && (
          <div className="sb-pinned">
            <div className="sb-pin-label">已置顶</div>
            {pinnedTasks.map(renderTask)}
          </div>
        )}

        {tree.groups.map(({ group, items }) => renderGroup(group, items))}

        {tree.orphans.length > 0 && (
          <div className="sb-gblock">
            <button
              className="sb-group orphan"
              onClick={() => setOrphanOpen((v) => !v)}
              title="未分组任务"
            >
              <span className={`g-chev${orphanOpen ? " open" : ""}`}>{ICON.chevron}</span>
              <span className="g-ico">{ICON.folderOpen}</span>
              <span className="g-name">未分组</span>
              <span className="g-count">{tree.orphans.length}</span>
            </button>
            {orphanOpen && tree.orphans.map(renderTask)}
          </div>
        )}

        {archived.length > 0 && (
          <div className="sb-archived">
            <button className="sb-group" onClick={() => setArchOpen((v) => !v)}>
              <span className={`g-chev${archOpen ? " open" : ""}`}>{ICON.chevron}</span>
              <span className="g-ico">{ICON.folder}</span>
              <span className="g-name">已归档</span>
              <span className="g-count">{archived.length}</span>
            </button>
            {archOpen && archived.map((s) => (
              <div key={s.id} className="task-row archived" title={s.title}>
                <span className="task-state" />
                <span className="task-title">{s.title}</span>
                <span className="task-ops">
                  <button title="恢复" onClick={() => onRestore(s.id)}>{ICON.restore}</button>
                  <button
                    title="删除"
                    onClick={() => {
                      // 归档区是唯一没有确认弹层的删除入口，加一道确认防止手滑
                      if (window.confirm(`删除「${s.title}」？删除后无法恢复。`)) onDelete(s.id);
                    }}
                  >×</button>
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 右下角 = 用户区（2026-12-01 用户要求：设置按钮右上角已有，左下角删掉） */}
      <div className="sb-foot">
        <button
          className={`sb-user-btn${accountOpen ? " on" : ""}`}
          onClick={() => setAccountOpen((v) => !v)}
          title={me ? `${me.display}（${me.name}）` : "登录或注册账户"}
        >
          <span className={`sb-avatar${me ? "" : " anon"}`}>
            {me ? (me.avatar || me.display.slice(0, 1) || "U") : ICON.user}
          </span>
          <span className="sb-user">
            <b>{me ? me.display : "未登录"}</b>
            <small>{me ? `@${me.name}` : `${groups.length} 个分组 · 点击登录`}</small>
          </span>
          <span className={`sb-dot${ready ? "" : " off"}`} title={ready ? "已连接" : "未连接"} />
        </button>

        {accountOpen && (
          <div className="sb-account-menu">
            {me ? (
              <>
                <div className="sam-head">
                  <b>{me.display}</b>
                  <small>@{me.name}</small>
                </div>
                <button onClick={() => { setAccountOpen(false); onAuth("profile"); }}>
                  {ICON.pencil}个人资料
                </button>
                <button onClick={() => { setAccountOpen(false); onAuth("login"); }}>
                  {ICON.user}切换账户
                </button>
                <button className="danger" onClick={() => { setAccountOpen(false); onLogout(); }}>
                  {ICON.restore}退出登录
                </button>
              </>
            ) : (
              <>
                <button onClick={() => { setAccountOpen(false); onAuth("login"); }}>
                  {ICON.user}登录
                </button>
                <button onClick={() => { setAccountOpen(false); onAuth("register"); }}>
                  {ICON.plusCircle}注册账户
                </button>
                <div className="sam-note">账户只存在本机，用来区分使用者和署名。</div>
              </>
            )}
          </div>
        )}
      </div>

      {menu && (
        <div className="task-menu" ref={menuRef} style={{ left: menu.x, top: menu.y }}>
          {menu.kind === "task" ? (
            <>
              <button onClick={() => { onPin(menu.id, !menu.pinned); setMenu(null); }}>
                {ICON.pin}{menu.pinned ? "取消置顶" : "置顶任务"}
              </button>
              <button onClick={() => {
                const s = sessions.find((x) => x.id === menu.id);
                setEditing(menu.id);
                setDraft(s?.title || "");
                setMenu(null);
              }}>{ICON.pencil}重命名</button>
              <button onClick={() => { onArchive(menu.id, true); setMenu(null); }}>{ICON.folder}{"归档"}</button>
              <button className="danger" onClick={() => {
                const s = sessions.find((x) => x.id === menu.id);
                if (window.confirm(`删除「${s?.title || "该任务"}」？删除后无法恢复。`)) onDelete(menu.id);
                setMenu(null);
              }}>
                {ICON.trash}删除
              </button>
            </>
          ) : (
            <>
              <button onClick={() => { onGroupPin(menu.id, !menu.pinned); setMenu(null); }}>
                {ICON.pin}{menu.pinned ? "取消置顶分组" : "置顶分组"}
              </button>
              <button onClick={() => {
                const g = groups.find((x) => x.id === menu.id);
                if (g) onGroupOpenFolder(g);
                setMenu(null);
              }}>{ICON.folderOpen}打开文件夹</button>
              <button onClick={() => {
                const g = groups.find((x) => x.id === menu.id);
                setEditingGroup(menu.id);
                setGroupDraft(g?.name || "");
                setMenu(null);
              }}>{ICON.pencil}编辑分组</button>
              <button className="danger" onClick={() => { onGroupRemove(menu.id); setMenu(null); }}>
                {ICON.trash}移除分组
              </button>
            </>
          )}
        </div>
      )}
    </aside>
  );
}
