"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { SessionMeta } from "./useSessions";

type Props = {
  sessions: SessionMeta[];
  archived: SessionMeta[];
  activeId: string;
  timeLabel: (ts: number) => string;
  onActivate: (id: string) => void;
  onNewSession: () => void;
  onRename: (id: string, title: string) => void;
  onPin: (id: string, pinned: boolean) => void;
  onArchive: (id: string, archive: boolean) => void;
  onRestore: (id: string) => void;
  onDelete: (id: string) => void;
  onOpenSettings: (section?: string) => void;
  onOpenAutomations: () => void;
  onOpenPlugins: () => void;
  onOpenSearch: () => void;
  ready: boolean;
};

const S = (d: string) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}
    strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d={d} />
  </svg>
);

const ICON = {
  plusCircle: S("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 8v8M8 12h8"),
  search: S("M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM21 21l-4.3-4.3"),
  automate: S("M4 7h9M4 12h13M4 17h7M19 5v4M17 7h4"),
  plugins: S("M4 5h6v6H4zM14 5h6v6h-6zM4 15h6v4H4zM14 15h6v4h-6z"),
  folder: S("M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"),
  clock: S("M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM12 7v5l3 2"),
  gear: S("M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM19.4 13a7.6 7.6 0 0 0 0-2l2-1.5-2-3.4-2.4.9a7.7 7.7 0 0 0-1.7-1L15 3h-4l-.3 2.5a7.7 7.7 0 0 0-1.7 1L6.6 5.6l-2 3.4L6.6 11a7.6 7.6 0 0 0 0 2l-2 1.5 2 3.4 2.4-.9c.5.4 1.1.8 1.7 1L11 21h4l.3-2.5c.6-.2 1.2-.6 1.7-1l2.4.9 2-3.4Z"),
  arrowLeft: S("M19 12H5M11 6l-6 6 6 6"),
  arrowRight: S("M5 12h14M13 6l6 6-6 6"),
  pin: S("M9 4h6l-1 6 4 3v2H6v-2l4-3-1-6ZM12 15v5"),
  dots: S("M6 12h.01M12 12h.01M18 12h.01"),
  restore: S("M4 10a8 8 0 1 1 2.3 5.7M4 4v6h6"),
};

type Bucket = { key: string; label: string; icon: "clock" | "folder"; items: SessionMeta[] };
type MenuState = { id: string; x: number; y: number; pinned: boolean } | null;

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
const ORDER = ["今天", "昨天", "最近 7 天", "最近 30 天", "更早"];

export default function Sidebar({
  sessions, archived, activeId, timeLabel, onActivate, onNewSession, onRename,
  onPin, onArchive, onRestore, onDelete,
  onOpenSettings, onOpenAutomations, onOpenPlugins, onOpenSearch, ready,
}: Props) {
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [visible, setVisible] = useState<Record<string, number>>({});
  const [menu, setMenu] = useState<MenuState>(null);
  const [archOpen, setArchOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "n") { e.preventDefault(); onNewSession(); }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); onOpenSearch(); }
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
  }, [onNewSession, onOpenSearch]);

  const pinned = useMemo(() => sessions.filter((s) => s.pinned), [sessions]);

  const buckets = useMemo<Bucket[]>(() => {
    const map = new Map<string, SessionMeta[]>();
    for (const s of sessions) {
      if (s.pinned) continue;
      const k = bucketOf(s.updated);
      if (!map.has(k)) map.set(k, []);
      map.get(k)!.push(s);
    }
    return ORDER.filter((k) => map.has(k)).map((k) => ({
      key: k,
      label: k,
      icon: k === "今天" || k === "昨天" ? "clock" : "folder",
      items: map.get(k)!.sort((a, b) => b.updated - a.updated),
    }));
  }, [sessions]);

  function commitRename(id: string) {
    if (draft.trim()) onRename(id, draft.trim());
    setEditing(null);
  }

  function openMenu(e: React.MouseEvent<HTMLButtonElement>, s: SessionMeta) {
    e.stopPropagation();
    const r = e.currentTarget.getBoundingClientRect();
    setMenu({ id: s.id, x: Math.max(8, r.right - 168), y: r.bottom + 4, pinned: s.pinned });
  }

  function renderTask(s: SessionMeta) {
    return (
      <div
        key={s.id}
        className={`task-row${s.id === activeId ? " active" : ""}`}
        onClick={() => onActivate(s.id)}
        onContextMenu={(e) => {
          e.preventDefault();
          const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
          setMenu({ id: s.id, x: Math.max(8, r.right - 168), y: r.top + 18, pinned: s.pinned });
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
          <button title="更多" onClick={(e) => openMenu(e, s)}>{ICON.dots}</button>
        </span>
      </div>
    );
  }

  return (
    <aside className="ws-sidebar">
      <div className="sb-head">
        <img src="/c4e-icon.png" alt="C4E" className="sb-logo" />
        <button className="sb-back" title="后退" onClick={() => history.back()}>{ICON.arrowLeft}</button>
        <button className="sb-back" title="前进" onClick={() => history.forward()}>{ICON.arrowRight}</button>
        <span className={`sb-badge${ready ? "" : " idle"}`} title={ready ? "内核在线" : "内核未连接"}>
          {ready ? "就绪" : "离线"}
        </span>
      </div>

      <div className="sb-quick">
        <button className="q-row" onClick={onNewSession}>
          <span className="q-ico">{ICON.plusCircle}</span>
          <span>新建任务</span>
          <kbd>Ctrl+N</kbd>
        </button>
        <button className="q-row" onClick={onOpenSearch}>
          <span className="q-ico">{ICON.search}</span>
          <span>搜索</span>
          <kbd>Ctrl+K</kbd>
        </button>
        <button className="q-row" onClick={onOpenAutomations}>
          <span className="q-ico">{ICON.automate}</span>
          <span>自动化</span>
        </button>
        <button className="q-row" onClick={onOpenPlugins}>
          <span className="q-ico">{ICON.plugins}</span>
          <span>插件市场</span>
        </button>
      </div>

      <div className="sb-scroll">
        {sessions.length === 0 && archived.length === 0 && (
          <div className="sb-empty">还没有任务，点上面新建一个</div>
        )}

        {pinned.length > 0 && (
          <div className="sb-pinned">
            <div className="sb-pin-label">已置顶</div>
            {pinned.map(renderTask)}
          </div>
        )}

        {buckets.map((b) => {
          const closed = collapsed[b.key];
          const n = visible[b.key] ?? 5;
          const shown = b.items.slice(0, n);
          return (
            <div key={b.key}>
              <button
                className="sb-group"
                onClick={() => setCollapsed((p) => ({ ...p, [b.key]: !p[b.key] }))}
              >
                <span className="g-ico">{b.icon === "clock" ? ICON.clock : ICON.folder}</span>
                <span className="g-name">{b.label}</span>
                <span className="g-count">{b.items.length}</span>
              </button>
              {!closed && (
                <>
                  {shown.map(renderTask)}
                  {b.items.length > shown.length && (
                    <button
                      className="sb-more"
                      onClick={() => setVisible((p) => ({ ...p, [b.key]: n + 5 }))}
                    >
                      显示更多
                    </button>
                  )}
                </>
              )}
            </div>
          );
        })}

        {archived.length > 0 && (
          <div className="sb-archived">
            <button className="sb-group" onClick={() => setArchOpen((v) => !v)}>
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
                  <button title="删除" onClick={() => onDelete(s.id)}>×</button>
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="sb-foot">
        <span className="sb-avatar">C4E</span>
        <span className="sb-user">
          <b>C4E Agent</b>
          <small>本地工作区</small>
        </span>
        <span className={`sb-dot${ready ? "" : " off"}`} title={ready ? "已连接" : "未连接"} />
        <button className="sb-gear" title="设置" onClick={() => onOpenSettings()}>
          {ICON.gear}
        </button>
      </div>

      {menu && (
        <div className="task-menu" ref={menuRef} style={{ left: menu.x, top: menu.y }}>
          <button onClick={() => { onPin(menu.id, !menu.pinned); setMenu(null); }}>
            {menu.pinned ? "取消置顶" : "置顶任务"}
          </button>
          <button onClick={() => {
            const s = sessions.find((x) => x.id === menu.id);
            setEditing(menu.id);
            setDraft(s?.title || "");
            setMenu(null);
          }}>重命名</button>
          <button onClick={() => { onArchive(menu.id, true); setMenu(null); }}>归档</button>
          <button className="danger" onClick={() => { onDelete(menu.id); setMenu(null); }}>删除</button>
        </div>
      )}
    </aside>
  );
}
