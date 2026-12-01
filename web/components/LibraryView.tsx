"use client";
/**
 * 文档树视图：文件夹树 + 条目卡片（形态复刻老项目 C4EAI 的 database.js）。
 *
 * 老项目交互逐条对应（js/database.js，搬运时逐行核对过）：
 * - 树骨架：根 = 系统根夹（笔记/文档）→ 分组树递归 → 叶子条目卡片；
 * - 按钮下沉到每个分组行（老项目 2026-09-25 定）：上传 / ＋条目 / 加子夹 /
 *   编辑 / 删除；系统根夹不给编辑与删除；
 * - 分组行下内联 intro（灰字，空显示占位）；空夹也显示，可先搭骨架（同日定）；
 * - 条目卡片默认折叠，展开时才取正文（老项目 2026-09-26 定：65 条正文 413KB，
 *   列表只拉元数据，正文按需一次）；
 * - 「移动到…」菜单：缩进列出全部分组 + 移出分组；分组防环由后端拦。
 *
 * 与老项目的差异（如实标注）：
 * - 📌 引用改为复制到剪贴板（老项目是往它自己的聊天输入框插占位，本项目
 *   输入框状态在另一层组件里，跨层写值不值得）；
 * - 老项目的上传者/年份筛选条不搬：library_entries 没有 owner 列（单机应用），
 *   改为一个走混合检索的搜索框（递归重叠切块 + 向量/关键词，见 library.py）。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { API_URL_LIB as API } from "./api";
import { Icon } from "./icons";

type Folder = {
  id: string; name: string; parent_id: string; intro: string;
  system: number; path: string; depth: number;
};
type EntryMeta = { id: string; title: string; folder_id: string; updated_at: number };
type LibData = { folders: Folder[]; counts: Record<string, number>; entries: EntryMeta[] };
type Hit = { id: string; title: string; snippet: string; score: number; via: string };

const OPEN_KEY = "c4e.lib.openGroups";

function loadOpen(): Record<string, boolean> {
  try {
    return JSON.parse(localStorage.getItem(OPEN_KEY) || "{}");
  } catch { return {}; }
}

export default function LibraryView({ open, onClose, onToast }: {
  open: boolean;
  onClose: () => void;
  onToast?: (msg: string) => void;
}) {
  const [data, setData] = useState<LibData | null>(null);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(loadOpen);
  /** 展开的条目（正文按需拉，拉过缓存，老项目 _dbEntries 同思路） */
  const [bodies, setBodies] = useState<Record<string, string>>({});
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [editingFolder, setEditingFolder] = useState<{ id: string; name: string; intro: string } | null>(null);
  const [newFolder, setNewFolder] = useState<{ parentId: string; name: string; intro: string } | null>(null);
  const [newEntry, setNewEntry] = useState<{ folderId: string; title: string; content: string } | null>(null);
  const [editingEntry, setEditingEntry] = useState<{ id: string; title: string; content: string } | null>(null);
  const [moveMenu, setMoveMenu] = useState<{ type: "entry" | "folder"; id: string } | null>(null);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [busy, setBusy] = useState(false);
  const searchRef = useRef<HTMLInputElement | null>(null);

  const refresh = useCallback(async () => {
    try {
      const d = await fetch(API.root, { cache: "no-store" }).then((r) => r.json());
      setData({ folders: d.folders || [], counts: d.counts || {}, entries: d.entries || [] });
    } catch {
      onToast?.("资料库加载失败");
    }
  }, [onToast]);

  useEffect(() => {
    if (open) void refresh();
  }, [open, refresh]);

  useEffect(() => {
    try { localStorage.setItem(OPEN_KEY, JSON.stringify(openGroups)); } catch { /* 忽略 */ }
  }, [openGroups]);

  async function act(fn: () => Promise<unknown>, okMsg?: string) {
    setBusy(true);
    try {
      const r = await fn() as { error?: string };
      if (r && r.error) return onToast?.(r.error);
      if (okMsg) onToast?.(okMsg);
      await refresh();
    } catch (e) {
      onToast?.(`操作失败：${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
    }
  }

  /** 展开条目：正文按需取（老项目 _dbEnsureContent：取过不重复取） */
  function toggleEntry(id: string) {
    setExpanded((p) => ({ ...p, [id]: !p[id] }));
    if (!bodies[id]) {
      fetch(API.entry(id), { cache: "no-store" })
        .then((r) => r.json())
        .then((d) => setBodies((p) => ({ ...p, [id]: d.content || "" })))
        .catch(() => {});
    }
  }

  async function doSearch() {
    const q = query.trim();
    if (!q) { setHits(null); return; }
    try {
      const r = await fetch(API.search(q), { cache: "no-store" }).then((x) => x.json());
      setHits(r.results || []);
      if (!r.results?.length) onToast?.("没有命中");
    } catch {
      onToast?.("搜索失败");
    }
  }

  async function upload(folderId: string, files: FileList | null) {
    if (!files?.length) return;
    setBusy(true);
    try {
      for (const f of Array.from(files)) {
        const fd = new FormData();
        fd.append("file", f);
        const r = await fetch(API.upload(folderId), { method: "POST", body: fd });
        const d = await r.json().catch(() => ({}));
        if (!r.ok || d.error) throw new Error(`${f.name}: ${d.error || d.detail || r.status}`);
      }
      onToast?.("已上传，切块与向量化完成");
      await refresh();
    } catch (e) {
      onToast?.(`上传失败：${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
    }
  }

  if (!open) return null;

  const folders = data?.folders || [];
  const entries = data?.entries || [];
  const byParent = new Map<string, Folder[]>();
  for (const f of folders) {
    const k = f.parent_id || "";
    if (!byParent.has(k)) byParent.set(k, []);
    byParent.get(k)!.push(f);
  }
  const entriesOf = (fid: string) => entries.filter((e) => e.folder_id === fid);
  /** 某夹及其全部后代下的条目（老项目 _gDescendants 同款计数口径） */
  function descendants(gid: string): string[] {
    const out = [gid];
    const walk = (p: string) => {
      for (const k of byParent.get(p) || []) { out.push(k.id); walk(k.id); }
    };
    walk(gid);
    return out;
  }
  function countOf(gid: string): number {
    return descendants(gid).reduce((n, id) => n + entriesOf(id).length, 0);
  }

  /** 「移动到…」菜单的候选：全部分组，缩进用 path 深度；分组自身及其后代排除 */
  function moveTargets(type: "entry" | "folder", id: string) {
    const banned = type === "folder" ? new Set(descendants(id)) : new Set<string>();
    const depth = (f: Folder) => f.path ? f.path.split("/").length - 1 : 0;
    return folders
      .filter((f) => !banned.has(f.id))
      .sort((a, b) => a.path.localeCompare(b.path))
      .map((f) => ({ id: f.id, label: `${"\u00a0".repeat(depth(f) * 2)}${f.name}` }));
  }

  function renderFolder(f: Folder): React.ReactNode {
    const kids = byParent.get(f.id) || [];
    const mine = entriesOf(f.id);
    const isOpen = !!openGroups[f.id];
    const hasKids = kids.length > 0 || mine.length > 0;
    return (
      <div className="lib-node" key={f.id}>
        <div className="lib-node-row">
          <span
            className={`lib-caret${isOpen ? " open" : ""}`}
            onClick={() => hasKids && setOpenGroups((p) => ({ ...p, [f.id]: !p[f.id] }))}
          >
            {hasKids ? <Icon name="chevronRight" size={12} /> : null}
          </span>
          <span className="lib-node-name" onClick={() => hasKids && setOpenGroups((p) => ({ ...p, [f.id]: !p[f.id] }))}>
            {f.name}
          </span>
          {f.system ? <span className="lib-sys-badge">内置</span> : null}
          <span className="lib-count">{countOf(f.id)}</span>
          <span className="lib-acts">
            <label className="lib-act" title={`上传到「${f.name}」`}>
              <Icon name="paperclip" size={13} />
              <input type="file" multiple hidden accept=".txt,.md,.pdf,.docx,.csv,.json,.py,.ts,.js,.html,.png,.jpg,.jpeg,.webp,.gif"
                onChange={(e) => { void upload(f.id, e.target.files); e.target.value = ""; }} />
            </label>
            <button className="lib-act" title="在此夹新增条目" onClick={() => setNewEntry({ folderId: f.id, title: "", content: "" })}>
              <span className="lib-act-plus">＋</span>
            </button>
            {!f.system && (
              <>
                <button className="lib-act" title="新建子分组" onClick={() => setNewFolder({ parentId: f.id, name: "", intro: "" })}>
                  <Icon name="folder" size={13} />
                </button>
                <button className="lib-act" title="编辑名称与简介"
                  onClick={() => setEditingFolder({ id: f.id, name: f.name, intro: f.intro || "" })}>
                  <Icon name="sliders" size={13} />
                </button>
                <button className="lib-act" title="移动到…" onClick={() => setMoveMenu({ type: "folder", id: f.id })}>
                  <Icon name="arrowDown" size={13} />
                </button>
                <button className="lib-act danger" title="删除分组（条目会上移，不删内容）"
                  onClick={() => {
                    if (!window.confirm(`删除分组「${f.name}」？子分组与条目会上移到父级，不删任何内容。`)) return;
                    void act(() => fetch(`${API.folder}?id=${encodeURIComponent(f.id)}`, { method: "DELETE" }).then((r) => r.json()), "已删除分组");
                  }}>
                  ×
                </button>
              </>
            )}
          </span>
        </div>
        <div className={`lib-intro${f.intro?.trim() ? "" : " empty"}`}>
          {f.intro?.trim() || "（无简介——写一句给智能体看的导航说明）"}
        </div>
        {newFolder?.parentId === f.id && (
          <div className="lib-form">
            <input className="lib-input" autoFocus placeholder="分组名" value={newFolder.name}
              onChange={(e) => setNewFolder({ ...newFolder, name: e.target.value })} />
            <textarea className="lib-input" rows={2} placeholder="简介（供智能体推理导航，可空）"
              value={newFolder.intro} onChange={(e) => setNewFolder({ ...newFolder, intro: e.target.value })} />
            <div className="lib-form-btns">
              <button className="pv-btn" disabled={busy || !newFolder.name.trim()}
                onClick={() => {
                  const payload = { ...newFolder };
                  setNewFolder(null);
                  void act(() => fetch(API.folder, {
                    method: "POST", headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload),
                  }).then((r) => r.json()), "已新建分组");
                }}>保存</button>
              <button className="pv-btn" onClick={() => setNewFolder(null)}>取消</button>
            </div>
          </div>
        )}
        {editingFolder?.id === f.id && (
          <div className="lib-form">
            <input className="lib-input" value={editingFolder.name}
              onChange={(e) => setEditingFolder({ ...editingFolder, name: e.target.value })} />
            <textarea className="lib-input" rows={2} placeholder="简介"
              value={editingFolder.intro}
              onChange={(e) => setEditingFolder({ ...editingFolder, intro: e.target.value })} />
            <div className="lib-form-btns">
              <button className="pv-btn" disabled={busy || !editingFolder.name.trim()}
                onClick={() => {
                  const payload = { id: editingFolder.id, name: editingFolder.name, intro: editingFolder.intro };
                  setEditingFolder(null);
                  void act(() => fetch(API.folder, {
                    method: "PATCH", headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload),
                  }).then((r) => r.json()), "已保存分组");
                }}>保存</button>
              <button className="pv-btn" onClick={() => setEditingFolder(null)}>取消</button>
            </div>
          </div>
        )}
        {isOpen && (
          <div className="lib-children">
            {kids.map(renderFolder)}
            {mine.map(renderEntry)}
          </div>
        )}
      </div>
    );
  }

  function renderEntry(e: EntryMeta): React.ReactNode {
    const isOpen = !!expanded[e.id];
    const editing = editingEntry?.id === e.id;
    return (
      <div className="lib-card" key={e.id}>
        <div className="lib-card-head" onClick={() => toggleEntry(e.id)}>
          <span className="lib-card-title">{e.title || "（未命名）"}</span>
          <span className="lib-card-acts" onClick={(ev) => ev.stopPropagation()}>
            <button className="lib-act" title="复制引用"
              onClick={() => {
                void navigator.clipboard.writeText(`【资料库】${e.title}\n(条目 id: ${e.id})`);
                onToast?.("引用已复制");
              }}>
              <Icon name="copy" size={12} />
            </button>
            <button className="lib-act" title="编辑"
              onClick={() => {
                toggleEntry(e.id);
                setEditingEntry({
                  id: e.id, title: e.title,
                  content: bodies[e.id] ?? "…",
                });
                if (!bodies[e.id]) {
                  fetch(API.entry(e.id), { cache: "no-store" })
                    .then((r) => r.json())
                    .then((d) => setEditingEntry((p) => (p && p.id === e.id ? { ...p, content: d.content || "" } : p)));
                }
              }}>
              <Icon name="sliders" size={12} />
            </button>
            <button className="lib-act" title="移动到…" onClick={() => setMoveMenu({ type: "entry", id: e.id })}>
              <Icon name="arrowDown" size={12} />
            </button>
            <button className="lib-act danger" title="删除条目"
              onClick={() => {
                if (!window.confirm(`删除条目「${e.title}」？不可恢复。`)) return;
                void act(() => fetch(API.entry(e.id), { method: "DELETE" }).then((r) => r.json()), "已删除条目");
              }}>
              ×
            </button>
          </span>
        </div>
        {isOpen && editing && editingEntry && (
          <div className="lib-form">
            <input className="lib-input" value={editingEntry.title}
              onChange={(ev) => setEditingEntry({ ...editingEntry, title: ev.target.value })} />
            <textarea className="lib-input" rows={8} value={editingEntry.content}
              onChange={(ev) => setEditingEntry({ ...editingEntry, content: ev.target.value })} />
            <div className="lib-form-btns">
              <button className="pv-btn" disabled={busy}
                onClick={() => {
                  const payload = { ...editingEntry };
                  setEditingEntry(null);
                  setBodies((p) => ({ ...p, [e.id]: payload.content }));
                  void act(() => fetch(API.entrySave, {
                    method: "PUT", headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload),
                  }).then((r) => r.json()), "已保存（切块与向量已更新）");
                }}>保存</button>
              <button className="pv-btn" onClick={() => setEditingEntry(null)}>取消</button>
            </div>
          </div>
        )}
        {isOpen && !editing && (
          <div className="lib-card-body">
            {bodies[e.id] !== undefined
              ? <pre className="lib-text">{bodies[e.id]}</pre>
              : <span className="lib-loading">加载中…</span>}
          </div>
        )}
      </div>
    );
  }

  const roots = byParent.get("") || [];
  const orphans = entriesOf("");

  return (
    <div className="dg-root" role="dialog" aria-label="文档树">
      <div className="dg-toolbar">
        <button className="dg-close" onClick={onClose} title="关闭">
          <Icon name="chevronDown" size={14} />
        </button>
        <b>文档树</b>
        <span className="dg-stats">
          {data ? `${data.folders.length} 分组 · ${data.entries.length} 条目` : "加载中…"}
        </span>
        <div className="dg-search">
          <input ref={searchRef} value={query} onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && void doSearch()}
            placeholder="混合检索（切块向量 + 关键词）" />
        </div>
        <button className="pv-btn" onClick={() => { setHits(null); void refresh(); }} disabled={busy}>刷新</button>
      </div>

      <div className="lib-body">
        {hits !== null && (
          <div className="lib-hits">
            <div className="lib-hits-head">
              命中 {hits.length} 条
              <button className="pv-btn" onClick={() => setHits(null)}>返回树</button>
            </div>
            {hits.map((h) => (
              <div className="lib-card" key={h.id}
                onClick={() => {
                  // 命中跳转：回到树视图并展开该条目（老项目无此交互，检索打通后补的顺路功能）
                  setHits(null);
                  setQuery("");
                  setExpanded((p) => ({ ...p, [h.id]: true }));
                  if (!bodies[h.id]) {
                    fetch(API.entry(h.id), { cache: "no-store" })
                      .then((r) => r.json())
                      .then((d) => setBodies((p) => ({ ...p, [h.id]: d.content || "" })));
                  }
                }}>
                <div className="lib-card-head">
                  <span className="lib-card-title">{h.title}</span>
                  <span className="lib-via">{h.via === "substring" ? "字面命中" : h.via === "vector" ? "语义" : "关键词"} · {h.score.toFixed(2)}</span>
                </div>
                <p className="lib-snippet">{h.snippet}</p>
              </div>
            ))}
          </div>
        )}
        {hits === null && (
          <>
            {roots.map(renderFolder)}
            {orphans.length > 0 && (
              <div className="lib-node">
                <div className="lib-node-row">
                  <span className="lib-caret" />
                  <span className="lib-node-name">未归组</span>
                  <span className="lib-count">{orphans.length}</span>
                </div>
                <div className="lib-intro empty">根级散条：在树里移动到想去的分组。</div>
                <div className="lib-children">{orphans.map(renderEntry)}</div>
              </div>
            )}
          </>
        )}
      </div>

      {moveMenu && (
        <div className="lib-move-mask" onClick={() => setMoveMenu(null)}>
          <div className="lib-move" onClick={(e) => e.stopPropagation()}>
            <b>移动到…</b>
            {moveTargets(moveMenu.type, moveMenu.id).map((t) => (
              <button key={t.id} className="lib-move-item"
                onClick={() => {
                  const m = moveMenu;
                  setMoveMenu(null);
                  if (m.type === "entry") {
                    void act(() => fetch(API.entrySave, {
                      method: "PUT", headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({ id: m.id, folderId: t.id }),
                    }).then((r) => r.json()), "已移动条目");
                  } else {
                    void act(() => fetch(API.folder, {
                      method: "PATCH", headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({ id: m.id, parentId: t.id }),
                    }).then((r) => r.json()), "已移动分组");
                  }
                }}>
                {t.label}
              </button>
            ))}
            <button className="lib-move-item" onClick={() => {
              const m = moveMenu;
              setMoveMenu(null);
              if (m.type === "entry") {
                void act(() => fetch(API.entrySave, {
                  method: "PUT", headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ id: m.id, folderId: "" }),
                }).then((r) => r.json()), "已移出分组");
              } else {
                void act(() => fetch(API.folder, {
                  method: "PATCH", headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ id: m.id, parentId: "" }),
                }).then((r) => r.json()), "已移到根级");
              }
            }}>移出分组（根级）</button>
          </div>
        </div>
      )}
    </div>
  );
}
