"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { API_URL } from "./api";
import type { FileNode } from "./types";
import { Icon } from "./icons";

export type SideTab = "产物" | "文件" | "记忆";

type Props = {
  onOpenFile: (path: string) => void;
  /** 会话 id：产出物按会话取（present 声明 + 轮次 diff），不是按 mtime 猜 */
  sessionId?: string;
  /** 当前任务所属分组的目录：右侧「工作区文件 / 所有产物」都按它取数 */
  root?: string;
  /** 一轮结束后递增，用于重取产物 */
  refreshKey?: number;
  /** 受控页签：左侧栏「记忆」入口要把右面板直接切到记忆页 */
  tab?: SideTab;
  onTab?: (t: SideTab) => void;
  /** 记忆面板（三层记忆快捷编辑）：由工作台注入，面板本身不关心数据来源 */
  memory?: React.ReactNode;
};

/** 产物：source=present 是模型主动声明的，source=diff 是轮次快照比对出来的 */
type Deliverable = {
  path: string;
  title: string;
  kind: string;
  source: "present" | "diff" | string;
  change: string;
  size: number;
  mtime: number;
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

const FOLDER_ICON = (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}
    strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />
  </svg>
);

const SEARCH_ICON = (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}
    strokeLinecap="round" aria-hidden>
    <circle cx="11" cy="11" r="7" />
    <path d="M21 21l-4.3-4.3" />
  </svg>
);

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

export default function TracePanel({ onOpenFile, sessionId, root, refreshKey, tab: tabProp, onTab, memory }: Props) {
  const [tabLocal, setTabLocal] = useState<SideTab>("产物");
  const tab = tabProp ?? tabLocal;
  const setTab = onTab ?? setTabLocal;
  const [files, setFiles] = useState<FileNode[]>([]);
  const [deliv, setDeliv] = useState<Deliverable[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");

  const [tree, setTree] = useState<FileNode[]>([]);
  const [children, setChildren] = useState<Record<string, FileNode[]>>({});
  const [open, setOpen] = useState<Set<string>>(new Set());
  /** 「文件」页搜索命中的平铺结果（树搜索走 recent 全量，按文件名过滤） */
  const [flatHits, setFlatHits] = useState<FileNode[] | null>(null);

  const loadRecent = useCallback(async () => {
    setLoading(true);
    try {
      const d = await fetch(API_URL.recent(root)).then((r) => r.json());
      setFiles(d.items || []);
      setTotal(d.total || 0);
    } catch {
      setFiles([]);
    } finally {
      setLoading(false);
    }
    // 产物优先看"这一轮给了什么/改了什么"，没声明才退回最近的改动
    if (sessionId) {
      try {
        const d = await fetch(API_URL.deliverables(sessionId), { cache: "no-store" }).then((r) => r.json());
        setDeliv(d.items || []);
      } catch {
        setDeliv([]);
      }
    } else {
      setDeliv([]);
    }
  }, [root, sessionId]);

  const loadTree = useCallback(async () => {
    try {
      const d = await fetch(API_URL.tree("", root)).then((r) => r.json());
      setTree(d.items || []);
    } catch {
      setTree([]);
    }
  }, [root]);

  // 切分组/切任务/一轮结束都要重取：产物是按会话算的，缓存必须失效
  useEffect(() => {
    setChildren({});
    setOpen(new Set());
    setTree([]);
    setFlatHits(null);
    loadRecent();
    loadTree();
  }, [loadRecent, loadTree, refreshKey]);

  async function toggleDir(node: FileNode) {
    if (open.has(node.path)) {
      setOpen((prev) => { const n = new Set(prev); n.delete(node.path); return n; });
      return;
    }
    if (!children[node.path]) {
      try {
        const d = await fetch(API_URL.tree(node.path, root)).then((r) => r.json());
        setChildren((prev) => ({ ...prev, [node.path]: d.items || [] }));
      } catch {
        setChildren((prev) => ({ ...prev, [node.path]: [] }));
      }
    }
    setOpen((prev) => new Set(prev).add(node.path));
  }

  // 「文件」页搜索：树是懒加载的，逐层过滤会漏掉没展开的目录，
  // 所以搜索时退回平铺列表（recent 全量）按文件名匹配，清空后回到树。
  useEffect(() => {
    const q = query.trim().toLowerCase();
    if (tab !== "文件" || !q) { setFlatHits(null); return; }
    let alive = true;
    const timer = window.setTimeout(async () => {
      try {
        const d = await fetch(API_URL.recent(root, 8, 1000)).then((r) => r.json());
        if (alive) {
          setFlatHits((d.items || []).filter((f: FileNode) => f.path.toLowerCase().includes(q)));
        }
      } catch {
        if (alive) setFlatHits([]);
      }
    }, 200);
    return () => { alive = false; window.clearTimeout(timer); };
  }, [query, tab, root]);

  function refreshAll() {
    setFlatHits(null);
    loadRecent();
    loadTree();
  }

  const shownFiles = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return files;
    return files.filter((f) => f.path.toLowerCase().includes(q));
  }, [files, query]);

  const shownDeliv = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return deliv;
    return deliv.filter(
      (d) => d.path.toLowerCase().includes(q) || (d.title || "").toLowerCase().includes(q),
    );
  }, [deliv, query]);

  const productCount = deliv.length || total;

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
              {n.type === "dir" && (
                <Icon name="chevronRight" size={11} className={open.has(n.path) ? "rot-90" : undefined} />
              )}
            </span>
            {n.type === "dir" ? (
              <span className="file-ico ico-dir">{FOLDER_ICON}</span>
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
          产物 {productCount > 0 && <span className="p-count">{productCount}</span>}
        </button>
        <button className={`sp-tab${tab === "文件" ? " on" : ""}`} onClick={() => setTab("文件")}>文件</button>
        <button className={`sp-tab${tab === "记忆" ? " on" : ""}`} onClick={() => setTab("记忆")}>记忆</button>
        {tab !== "记忆" && (
          <button className="icon-btn sp-x" title="刷新" onClick={refreshAll} style={{ marginLeft: "auto" }}>⟳</button>
        )}
      </div>

      {tab !== "记忆" && (
        <div className="sp-root" title={root || ""}>
          <span className="sp-root-ico">{FOLDER_ICON}</span>
          <span className="sp-root-path">{root || "默认工作区"}</span>
        </div>
      )}

      <div className={`sp-body${tab === "记忆" ? " sp-body-mem" : ""}`}>
        {tab === "记忆" && (memory || <div className="empty-hint">记忆面板不可用</div>)}
        {tab !== "记忆" && (
          <div className="panel-tools">
            <div className="pt-search">
              <span>{SEARCH_ICON}</span>
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={tab === "产物" ? "筛选产出文件" : "筛选文件名"}
              />
            </div>
          </div>
        )}

        {tab === "产物" && (
          <>
            {loading && <div className="empty-hint">读取中…</div>}

            {/* 一、本次任务声明的产出：present（模型说"这是我给你的"） */}
            {!loading && shownDeliv.length > 0 && (
              <>
                {shownDeliv.map((d) => {
                  const m = metaOf(d.path);
                  const dir = d.path.includes("/") ? d.path.slice(0, d.path.lastIndexOf("/")) : "";
                  return (
                    <button key={d.path} className="file-row" onClick={() => onOpenFile(d.path)} title={d.path}>
                      <span className="file-ico" style={{ background: `${m.color}22`, color: m.color }}>{m.label}</span>
                      <span className="f-name">
                        {d.title || d.path.split("/").pop()}
                        <span className={`d-src ${d.source}`}>
                          {d.source === "present" ? "本轮产出" : d.change === "add" ? "新建" : "已修改"}
                        </span>
                        {dir && (
                          <span style={{ color: "var(--color-foreground-subtlest)", fontSize: 11, marginLeft: 6 }}>
                            {dir}
                          </span>
                        )}
                      </span>
                      <span className="f-ext">{sizeLabel(d.size) || ago(d.mtime)}</span>
                    </button>
                  );
                })}
              </>
            )}

            {/* 二、兜底：分组目录里最近改过的文件（没声明过产物时才有意义） */}
            {!loading && shownDeliv.length === 0 && shownFiles.length > 0 && (
              <>
                <div className="sp-sub">分组内最近改动</div>
                {shownFiles.map((f) => {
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

            {!loading && shownDeliv.length === 0 && shownFiles.length === 0 && (
              <div className="empty-hint">
                {files.length === 0 ? "这个分组文件夹里还没有产出" : "没有匹配的文件"}
              </div>
            )}
          </>
        )}

        {tab === "文件" && (
          <>
            {query.trim() ? (
              flatHits === null ? (
                <div className="empty-hint">搜索中…</div>
              ) : flatHits.length === 0 ? (
                <div className="empty-hint">没有匹配的文件</div>
              ) : (
                flatHits.map((f) => {
                  const m = metaOf(f.name);
                  const dir = f.path.includes("/") ? f.path.slice(0, f.path.lastIndexOf("/")) : "";
                  return (
                    <button key={f.path} className="file-row" onClick={() => onOpenFile(f.path)} title={f.path}>
                      <span className="file-ico" style={{ background: `${m.color}22`, color: m.color }}>{m.label}</span>
                      <span className="f-name">
                        {f.name}
                        {dir && <span style={{ color: "var(--color-foreground-subtlest)", fontSize: 11, marginLeft: 6 }}>{dir}</span>}
                      </span>
                    </button>
                  );
                })
              )
            ) : (
              <>
                {tree.length === 0 && <div className="empty-hint">这个分组文件夹是空的</div>}
                {renderTree(tree, 0)}
              </>
            )}
          </>
        )}
      </div>
    </>
  );
}
