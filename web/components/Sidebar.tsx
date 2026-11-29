"use client";

import { useEffect, useState } from "react";
import { API_URL } from "./api";
import type { FileNode } from "./types";
import type { SessionMeta } from "./useSessions";

type Props = {
  sessions: SessionMeta[];
  activeId: string;
  timeLabel: (ts: number) => string;
  onActivate: (id: string) => void;
  onNewSession: () => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  onBack: () => void;
  onOpenFile: (path: string) => void;
  onOpenSettings: () => void;
  ready: boolean;
};

const NAV = [
  { icon: "＋", label: "新建任务", action: "new" },
  { icon: "✦", label: "助理", beta: true },
  { icon: "⚙", label: "专家·技能·连接器" },
  { icon: "◷", label: "定时任务" },
  { icon: "▤", label: "资料库" },
  { icon: "◇", label: "发现", action: "back" },
];

export default function Sidebar({
  sessions, activeId, timeLabel, onActivate, onNewSession, onRename, onDelete,
  onBack, onOpenFile, onOpenSettings, ready,
}: Props) {
  const [tree, setTree] = useState<FileNode[]>([]);
  const [children, setChildren] = useState<Record<string, FileNode[]>>({});
  const [openDirs, setOpenDirs] = useState<Set<string>>(new Set());
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");

  useEffect(() => {
    fetch(API_URL.tree("")).then((r) => r.json()).then((d) => setTree(d.items || [])).catch(() => {});
  }, []);

  async function toggle(node: FileNode) {
    if (openDirs.has(node.path)) {
      setOpenDirs((prev) => { const n = new Set(prev); n.delete(node.path); return n; });
      return;
    }
    if (!children[node.path]) {
      try {
        const d = await fetch(API_URL.tree(node.path)).then((r) => r.json());
        setChildren((prev) => ({ ...prev, [node.path]: d.items || [] }));
      } catch { setChildren((prev) => ({ ...prev, [node.path]: [] })); }
    }
    setOpenDirs((prev) => new Set(prev).add(node.path));
  }

  function renderNodes(nodes: FileNode[], depth: number): React.ReactNode {
    return nodes.map((n) => (
      <div key={n.path}>
        <button className="tree-row" style={{ paddingLeft: 8 + depth * 13 }}
          onClick={() => (n.type === "dir" ? toggle(n) : onOpenFile(n.path))} title={n.path}>
          <span className="tree-icon">{n.type === "dir" ? (openDirs.has(n.path) ? "▾" : "▸") : "·"}</span>
          <span className="tree-name">{n.name}</span>
        </button>
        {n.type === "dir" && openDirs.has(n.path) && renderNodes(children[n.path] || [], depth + 1)}
      </div>
    ));
  }

  function navClick(item: (typeof NAV)[number]) {
    if (item.action === "new") onNewSession();
    if (item.action === "back") onBack();
  }

  const filtered = query.trim()
    ? sessions.filter((s) => s.title.toLowerCase().includes(query.trim().toLowerCase()))
    : sessions;
  const recent = filtered.slice(0, 6);
  const groups = Array.from(new Set(sessions.map((s) => s.group)));

  function commitRename(id: string) {
    if (draft.trim()) onRename(id, draft.trim());
    setEditing(null);
  }

  return (
    <aside className="sidebar">
      <div className="sidebar-head">
        <img src="/c4e-icon.png" alt="C4E" className="sidebar-logo" />
        <div className="sidebar-brand">C4E Agent <small>v2</small></div>
        <button className="icon-btn" onClick={onOpenSettings} title="设置">⚙</button>
        <button className="icon-btn" onClick={onBack} title="主页">⌂</button>
      </div>

      <div className="sidebar-search">
        <span>⌕</span>
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索会话" />
      </div>

      <div className="nav-list">
        {NAV.map((item) => (
          <button key={item.label} className="nav-row" onClick={() => navClick(item)}>
            <span className="nav-ico">{item.icon}</span>
            <span>{item.label}</span>
            {item.beta && <span className="beta">BETA</span>}
          </button>
        ))}
      </div>

      <div className="nav-separator" />
      <div className="section-head">
        <span>最近</span>
        <button className="sec-act" onClick={onNewSession} title="新建会话">＋</button>
      </div>
      <div className="session-list">
        {recent.length === 0 && <div className="empty-hint">还没有会话，点上方新建</div>}
        {recent.map((s) => (
          <div key={s.id}
            className={`session-row${s.id === activeId ? " active" : ""}`}
            onClick={() => onActivate(s.id)}>
            {s.running && <span className="session-dot" />}
            {editing === s.id ? (
              <input autoFocus className="session-title" value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onBlur={() => commitRename(s.id)}
                onKeyDown={(e) => { if (e.key === "Enter") commitRename(s.id); if (e.key === "Escape") setEditing(null); }}
                onClick={(e) => e.stopPropagation()} />
            ) : (
              <span className="session-title" onDoubleClick={(e) => { e.stopPropagation(); setEditing(s.id); setDraft(s.title); }}
                title="双击重命名">{s.title}</span>
            )}
            <span className="session-time">{timeLabel(s.updated)}</span>
            <span className="session-ops">
              <button title="重命名" onClick={(e) => { e.stopPropagation(); setEditing(s.id); setDraft(s.title); }}>✎</button>
              <button title="删除" onClick={(e) => { e.stopPropagation(); onDelete(s.id); }}>×</button>
            </span>
          </div>
        ))}
        {!query && sessions.length > 6 && <div className="empty-hint" style={{ paddingLeft: 9 }}>查看更多 ({sessions.length - 6})</div>}
      </div>

      {groups.length > 1 && groups.map((g) => (
        <div key={g}>
          <div className="nav-separator" />
          <div className="group-head"><span className="grp-ico">▸</span>{g}</div>
          <div className="session-list">
            {sessions.filter((s) => s.group === g && !recent.includes(s)).slice(0, 4).map((s) => (
              <div key={s.id} className={`session-row${s.id === activeId ? " active" : ""}`} onClick={() => onActivate(s.id)}>
                <span className="session-title">{s.title}</span>
                <span className="session-time">{timeLabel(s.updated)}</span>
              </div>
            ))}
          </div>
        </div>
      ))}

      <div className="nav-separator" />
      <div className="section-head"><span>工作区文件</span></div>
      <div className="tree-section">{renderNodes(tree, 0)}</div>

      <div className="sidebar-foot">
        <span className="user-avatar">C4E</span>
        <span className="user-meta"><b>C4E Agent</b><small>本地工作区</small></span>
        <span className={`dot ${ready ? "" : "off"}`} title={ready ? "已连接" : "未连接"} />
      </div>
    </aside>
  );
}
