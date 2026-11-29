"use client";

import { useCallback, useEffect, useState } from "react";
import { API_URL } from "./api";
import type { FileNode, SessionInfo } from "./types";

type Props = {
  sessionId: string;
  onSessionChange: (id: string) => void;
  onNewSession: () => void;
  onBack: () => void;
  onOpenFile: (path: string) => void;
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
  sessionId,
  onSessionChange,
  onNewSession,
  onBack,
  onOpenFile,
}: Props) {
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [tree, setTree] = useState<FileNode[]>([]);
  const [children, setChildren] = useState<Record<string, FileNode[]>>({});
  const [openDirs, setOpenDirs] = useState<Set<string>>(new Set());
  const [ready, setReady] = useState(false);

  const loadSessions = useCallback(() => {
    fetch(API_URL.sessions)
      .then((r) => r.json())
      .then((d) => setSessions(d.sessions || []))
      .catch(() => {});
  }, []);

  useEffect(() => {
    fetch(API_URL.tree(""))
      .then((r) => r.json())
      .then((d) => setTree(d.items || []))
      .catch(() => {});
    fetch(API_URL.status)
      .then((r) => r.json())
      .then(() => setReady(true))
      .catch(() => setReady(false));
    loadSessions();
  }, [loadSessions, sessionId]);

  async function toggle(node: FileNode) {
    if (openDirs.has(node.path)) {
      setOpenDirs((prev) => {
        const next = new Set(prev);
        next.delete(node.path);
        return next;
      });
      return;
    }
    if (!children[node.path]) {
      try {
        const d = await fetch(API_URL.tree(node.path)).then((r) => r.json());
        setChildren((prev) => ({ ...prev, [node.path]: d.items || [] }));
      } catch {
        setChildren((prev) => ({ ...prev, [node.path]: [] }));
      }
    }
    setOpenDirs((prev) => new Set(prev).add(node.path));
  }

  function renderNodes(nodes: FileNode[], depth: number): React.ReactNode {
    return nodes.map((n) => (
      <div key={n.path}>
        <button
          className="tree-row"
          style={{ paddingLeft: 8 + depth * 13 }}
          onClick={() => (n.type === "dir" ? toggle(n) : onOpenFile(n.path))}
          title={n.path}
        >
          <span className="tree-icon">
            {n.type === "dir" ? (openDirs.has(n.path) ? "▾" : "▸") : "·"}
          </span>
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

  return (
    <aside className="sidebar">
      <div className="sidebar-head">
        <img src="/c4e-icon.png" alt="C4E" className="sidebar-logo" />
        <div className="sidebar-brand">C4E Agent <small>v2</small></div>
        <button className="icon-btn" onClick={onBack} title="主页">⌂</button>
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
      <div className="section-title">最近</div>
      <div className="session-list">
        {sessions.length === 0 && <div className="empty-hint">还没有会话</div>}
        {sessions.map((s) => (
          <button
            key={s.id}
            className={`session-row${s.id === sessionId ? " active" : ""}`}
            onClick={() => onSessionChange(s.id)}
            title={s.id}
          >
            <span className="session-title">{s.title}</span>
          </button>
        ))}
      </div>

      <div className="nav-separator" />
      <div className="section-title">工作区文件</div>
      <div className="tree-section">{renderNodes(tree, 0)}</div>

      <div className="sidebar-foot">
        <span className={`dot ${ready ? "" : "off"}`} />
        {ready ? "已连接" : "未连接"}
        <span className="foot-id">{sessionId.slice(0, 8) || "初始化中"}</span>
      </div>
    </aside>
  );
}
