"use client";

/**
 * 新建任务 = 先建（或选）一个分组，再在里面建任务。
 *
 * 为什么要强制分组：
 * 分组就是项目文件夹（Cursor workspace / Claude Code cwd / ZCode task_group），
 * 任务的工具读写、右侧「工作区文件 / 所有产物」都按这个目录取数。
 * 没有分组就没有归属目录，产物面板只能看全机——那不是产品该有的样子。
 *
 * 不选文件夹时：默认工作区下建同名目录（后端 default_group_path 负责）。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { API_URL } from "./api";
import type { GroupMeta } from "./useSessions";

type Props = {
  open: boolean;
  root: string;
  groups: GroupMeta[];
  onClose: () => void;
  onCreateGroup: (input: { name: string; path?: string }) => Promise<GroupMeta>;
  onCreateSession: (groupId: string, title?: string) => Promise<string>;
};

const S = (d: string) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}
    strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d={d} />
  </svg>
);

const ICON = {
  folder: S("M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"),
  up: S("M12 19V5M6 11l6-6 6 6"),
  drive: S("M4 5h16v6H4zM4 13h16v6H4z"),
};

/** 拼一个展示/提交用的路径：沿用当前系统的分隔符 */
function joinPath(root: string, name: string): string {
  if (!root) return name;
  const sep = root.includes("\\") ? "\\" : "/";
  const clean = name.replace(/[\\/:*?"<>|]/g, "-").trim();
  return `${root.replace(/[\\/]+$/, "")}${sep}${clean}`;
}

/** 目录选择器：列本机目录，替代桌面端原生文件夹选择框 */
function FolderPicker({
  initial,
  onPick,
  onClose,
}: {
  initial: string;
  onPick: (path: string) => void;
  onClose: () => void;
}) {
  const [cur, setCur] = useState(initial);
  const [parent, setParent] = useState("");
  const [items, setItems] = useState<{ name: string; path: string }[]>([]);
  const [drives, setDrives] = useState<string[]>([]);
  const [err, setErr] = useState("");

  const load = useCallback(async (p: string) => {
    try {
      const r = await fetch(API_URL.fsDirs(p), { cache: "no-store" }).then((x) => x.json());
      if (r.error) {
        setErr(r.error);
        return;
      }
      setErr("");
      setCur(r.path);
      setParent(r.parent || "");
      setItems(r.items || []);
      setDrives(r.drives || []);
    } catch (e) {
      setErr(`读取失败：${e}`);
    }
  }, []);

  useEffect(() => {
    void load(initial);
  }, [initial, load]);

  return (
    <div className="fp-box">
      <div className="fp-path" title={cur}>{cur || "（未选择）"}</div>
      <div className="fp-list">
        {parent && (
          <button className="fp-row" onClick={() => load(parent)}>
            <span className="fp-ico">{ICON.up}</span>
            <span>上一级</span>
          </button>
        )}
        {drives.map((d) => (
          <button key={d} className="fp-row" onClick={() => load(d)}>
            <span className="fp-ico">{ICON.drive}</span>
            <span>{d}</span>
          </button>
        ))}
        {items.map((it) => (
          <button key={it.path} className="fp-row" onClick={() => load(it.path)} title={it.path}>
            <span className="fp-ico">{ICON.folder}</span>
            <span className="fp-name">{it.name}</span>
          </button>
        ))}
        {!err && items.length === 0 && drives.length === 0 && (
          <div className="fp-empty">这个目录下没有子文件夹</div>
        )}
        {err && <div className="fp-empty">{err}</div>}
      </div>
      <div className="fp-foot">
        <button className="zc-btn" onClick={onClose}>取消</button>
        <button className="zc-btn primary" onClick={() => onPick(cur)}>选择此文件夹</button>
      </div>
    </div>
  );
}

export default function NewTaskDialog({
  open, root, groups, onClose, onCreateGroup, onCreateSession,
}: Props) {
  const [name, setName] = useState("");
  const [path, setPath] = useState("");
  const [pathTouched, setPathTouched] = useState(false);
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    setName("");
    setPath("");
    setPathTouched(false);
    setPicking(false);
    setBusy(false);
    setErr("");
    window.setTimeout(() => inputRef.current?.focus(), 30);
  }, [open]);

  // 名称变化时同步默认落点，直到用户手动挑过文件夹
  useEffect(() => {
    if (pathTouched) return;
    setPath(name.trim() ? joinPath(root, name.trim()) : "");
  }, [name, root, pathTouched]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const canSubmit = name.trim().length > 0 && !busy;

  async function submit() {
    if (!canSubmit) {
      setErr("先给这个分组起个名字");
      inputRef.current?.focus();
      return;
    }
    setBusy(true);
    setErr("");
    try {
      const group = await onCreateGroup({
        name: name.trim(),
        // 用户没改过路径就不传：交给后端在默认工作区下建同名目录
        path: pathTouched ? path.trim() : undefined,
      });
      await onCreateSession(group.id);
      onClose();
    } catch (e) {
      const msg = String(e);
      setErr(msg.includes("409") ? "这个文件夹已经属于另一个分组了" : `创建失败：${msg}`);
      setBusy(false);
    }
  }

  async function pickExisting(g: GroupMeta) {
    setBusy(true);
    try {
      await onCreateSession(g.id);
      onClose();
    } catch (e) {
      setErr(`创建失败：${e}`);
      setBusy(false);
    }
  }

  return (
    <div className="modal-mask" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal-card nt-card" role="dialog" aria-label="新建任务">
        <div className="nt-head">
          <b>新建任务</b>
          <small>先给分组起名，任务产出的文件都放在这个文件夹里</small>
          <button className="icon-btn" onClick={onClose} title="关闭">×</button>
        </div>

        <div className="nt-body">
          <label className="nt-label" htmlFor="nt-name">分组名称</label>
          <input
            id="nt-name"
            ref={inputRef}
            className="nt-input"
            value={name}
            placeholder="例如：论文实验 / 客户交付 / 课程作业"
            onChange={(e) => { setName(e.target.value); setErr(""); }}
            onKeyDown={(e) => { if (e.key === "Enter") void submit(); }}
          />

          <div className="nt-label-row">
            <span className="nt-label">文件夹</span>
            <button className="nt-link" onClick={() => setPicking((v) => !v)}>
              {picking ? "收起" : "更改文件夹…"}
            </button>
          </div>
          <div className="nt-path" title={path}>
            <span className="nt-path-ico">{ICON.folder}</span>
            <span className="nt-path-text">
              {path ? path : `默认工作区下按名称新建：${root || "workspace"}`}
            </span>
          </div>
          {!pathTouched && name.trim() && (
            <div className="nt-hint">不选文件夹时，会在这里创建同名目录</div>
          )}

          {picking && (
            <FolderPicker
              initial={path || root}
              onPick={(p) => { setPath(p); setPathTouched(true); setPicking(false); }}
              onClose={() => setPicking(false)}
            />
          )}

          {groups.length > 0 && (
            <div className="nt-existing">
              <div className="nt-label-row">
                <span className="nt-label">或直接放进已有分组</span>
              </div>
              <div className="nt-groups">
                {groups.map((g) => (
                  <button key={g.id} className="nt-group" onClick={() => void pickExisting(g)} title={g.path}>
                    <span className="nt-group-ico">{ICON.folder}</span>
                    <span className="nt-group-name">{g.name}</span>
                    <span className="nt-group-count">{g.taskCount}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {err && <div className="nt-err">{err}</div>}
        </div>

        <div className="nt-foot">
          <span className="nt-foot-hint">Enter 创建 · Esc 取消</span>
          <button className="zc-btn" onClick={onClose}>取消</button>
          <button className="zc-btn primary" disabled={!canSubmit} onClick={() => void submit()}>
            {busy ? "创建中…" : "创建任务"}
          </button>
        </div>
      </div>
    </div>
  );
}
