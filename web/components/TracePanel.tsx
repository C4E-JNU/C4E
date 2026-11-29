"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { API_URL } from "./api";
import type { FileNode } from "./types";

type Props = {
  onOpenFile: (path: string) => void;
  onToast: (msg: string) => void;
  /** 会话 id：切换会话时重新拉取产出 */
  sessionId?: string;
};

const EXT_META: Record<string, { label: string; color: string }> = {
  md: { label: "MD", color: "#4aa8d8" },
  py: { label: "PY", color: "#3572A5" },
  ts: { label: "TS", color: "#3178c6" },
  tsx: { label: "TSX", color: "#3178c6" },
  js: { label: "JS", color: "#c9a227" },
  json: { label: "{}", color: "#8a6d3b" },
  html: { label: "<>", color: "#e34c26" },
  css: { label: "#", color: "#563d7c" },
  yml: { label: "YML", color: "#cb171e" },
  yaml: { label: "YML", color: "#cb171e" },
  toml: { label: "TML", color: "#9c4221" },
  txt: { label: "TXT", color: "#8a8a8a" },
  csv: { label: "CSV", color: "#1e8a3e" },
  sh: { label: "$", color: "#1e8a3e" },
  bat: { label: "BAT", color: "#1e8a3e" },
};

function metaOf(name: string) {
  const ext = name.split(".").pop()?.toLowerCase() || "";
  return EXT_META[ext] || { label: ext ? ext.slice(0, 3).toUpperCase() : "·", color: "#8a8a8a" };
}

function sizeLabel(n: number): string {
  if (!n) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function ago(ts: number): string {
  if (!ts) return "";
  const m = Math.floor((Date.now() / 1000 - ts) / 60);
  if (m < 1) return "刚刚";
  if (m < 60) return `${m} 分钟前`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} 小时前`;
  const d = Math.floor(h / 24);
  if (d < 30) return `${d} 天前`;
  return new Date(ts * 1000).toLocaleDateString("zh-CN");
}

export default function TracePanel({ onOpenFile, sessionId }: Props) {
  void sessionId;
  const [tab, setTab] = useState<"产物" | "文件">("产物");
  const [files, setFiles] = useState<FileNode[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");

  const [tree, setTree] = useState<FileNode[]>([]);
  const [children, setChildren] = useState<Record<string, FileNode[]>>({});
  const [open, setOpen] = useState<Set<string>>(new Set());

  const loadRecent = useCallback(async () => {
    setLoading(true);
    try {
      const d = await fetch(API_URL.recent()).then((r) => r.json());
      setFiles(d.items || []);
      setTotal(d.total || 0);
    } catch {
      setFiles([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadRecent();
    fetch(API_URL.tree(""))
      .then((r) => r.json())
      .then((d) => setTree(d.items || []))
      .catch(() => {});
  }, [loadRecent]);

  async function toggleDir(node: FileNode) {
    if (open.has(node.path)) {
      setOpen((prev) => { const n = new Set(prev); n.delete(node.path); return n; });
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
    setOpen((prev) => new Set(prev).add(node.path));
  }

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return files;
    return files.filter((f) => f.path.toLowerCase().includes(q));
  }, [files, query]);

  function renderTree(nodes: FileNode[], depth: number): React.ReactNode {
    return nodes.map((n) => {
      const m = metaOf(n.name);
      return (
        <div key={n.path}>
          <button
            className="tree-row"
            style={{ paddingLeft: 4 + depth * 12 }}
            onClick={() => (n.type === "dir" ? toggleDir(n) : onOpenFile(n.path))}
            title={n.path}
          >
            <span className="t-arrow">
              {n.type === "dir" ? (open.has(n.path) ? "▾" : "▸") : ""}
            </span>
            {n.type === "dir" ? (
              <span className="file-ico" style={{ background: "var(--color-file-node)", color: "var(--color-file-node-foreground)" }}>▸</span>
            ) : (
              <span className="file-ico" style={{ background: `${m.color}22`, color: m.color }}>{m.label}</span>
            )}
            <span className="t-name">{n.name}</span>
            {n.type === "file" && <span className="t-size">{sizeLabel(n.size ?? 0)}</span>}
          </button>
          {n.type === "dir" && open.has(n.path) && renderTree(children[n.path] || [], depth + 1)}
        </div>
      );
    });
  }

  return (
    <>
      <div className="sp-head">
        <button className={`sp-tab${tab === "产物" ? " on" : ""}`} onClick={() => setTab("产物")}>
          产物 {total > 0 && <span className="p-count">{total}</span>}
        </button>
        <button className={`sp-tab${tab === "文件" ? " on" : ""}`} onClick={() => setTab("文件")}>文件</button>
        <button className="icon-btn sp-x" title="刷新" onClick={loadRecent} style={{ marginLeft: "auto" }}>⟳</button>
      </div>

      <div className="sp-body">
        <div className="panel-tools">
          <div className="pt-search">
            <span>⌕</span>
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={tab === "产物" ? "筛选产出文件" : "筛选文件名"}
            />
          </div>
        </div>

        {tab === "产物" && (
          <>
            {loading && <div className="empty-hint">读取中…</div>}
            {!loading && shown.length === 0 && (
              <div className="empty-hint">
                {files.length === 0 ? "工作区还没有文件" : "没有匹配的文件"}
              </div>
            )}
            {shown.map((f) => {
              const m = metaOf(f.name);
              const dir = f.path.includes("/") ? f.path.slice(0, f.path.lastIndexOf("/")) : "";
              return (
                <button key={f.path} className="file-row" onClick={() => onOpenFile(f.path)} title={f.path}>
                  <span className="file-ico" style={{ background: `${m.color}22`, color: m.color }}>{m.label}</span>
                  <span className="f-name">
                    {f.name}
                    {dir && <span style={{ color: "var(--color-foreground-subtlest)", fontSize: 11, marginLeft: 6 }}>{dir}</span>}
                  </span>
                  <span className="f-ext">{ago(f.mtime ?? 0)}</span>
                </button>
              );
            })}
          </>
        )}

        {tab === "文件" && (
          <>
            {tree.length === 0 && <div className="empty-hint">工作区为空</div>}
            {renderTree(tree, 0)}
          </>
        )}
      </div>
    </>
  );
}
