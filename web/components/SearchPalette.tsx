"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { GroupMeta, SessionMeta } from "./useSessions";

type Props = {
  open: boolean;
  sessions: SessionMeta[];
  groups?: GroupMeta[];
  timeLabel: (ts: number) => string;
  onClose: () => void;
  onPick: (id: string) => void;
  onNew: () => void;
};

/** Ctrl+K 任务搜索：过滤（任务标题 + 分组名）+ 上下键 + 回车打开 */
export default function SearchPalette({ open, sessions, groups = [], timeLabel, onClose, onPick, onNew }: Props) {
  const [q, setQ] = useState("");
  const [idx, setIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setQ("");
      setIdx(0);
      window.setTimeout(() => inputRef.current?.focus(), 30);
    }
  }, [open]);

  const nameOf = (id?: string | null) => groups.find((g) => g.id === id)?.name || "未分组";

  const list = useMemo(() => {
    const k = q.trim().toLowerCase();
    const sorted = [...sessions].sort((a, b) => b.updated - a.updated);
    if (!k) return sorted;
    return sorted.filter(
      (s) => s.title.toLowerCase().includes(k) || nameOf(s.groupId).toLowerCase().includes(k),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessions, groups, q]);

  useEffect(() => { setIdx(0); }, [q]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); onClose(); }
      if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(i + 1, list.length - 1)); }
      if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(i - 1, 0)); }
      if (e.key === "Enter") {
        e.preventDefault();
        if (list[idx]) onPick(list[idx].id);
        else onNew();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, list, idx, onPick, onNew, onClose]);

  if (!open) return null;

  return (
    <div className="palette-mask" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="palette" role="dialog" aria-label="搜索任务">
        <div className="palette-input">
          <span>⌕</span>
          <input
            ref={inputRef}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="搜索任务，回车打开"
          />
          <span className="palette-esc">ESC</span>
        </div>
        <div className="palette-list">
          {list.length === 0 && <div className="empty-hint">没有匹配的任务</div>}
          {list.map((s, i) => (
            <button
              key={s.id}
              className={`palette-item${i === idx ? " on" : ""}`}
              onMouseEnter={() => setIdx(i)}
              onClick={() => onPick(s.id)}
            >
              <span className="pi-title">
                <small className="pi-group">{nameOf(s.groupId)}</small>
                {s.title}
              </span>
              <span className="pi-time">{timeLabel(s.updated)}</span>
            </button>
          ))}
        </div>
        <div className="palette-foot">
          <span>↑↓ 选择 · ↵ 打开 · ESC 关闭</span>
          <button className="pi-new" onClick={onNew}>＋ 新建任务</button>
        </div>
      </div>
    </div>
  );
}
