"use client";

/**
 * 新建任务页上的"落点分组"选择器。
 *
 * 主流对照：WorkBuddy / Cursor 新建会话时默认落在上次用的工作区，点名字可以换，
 * 也可以就地新建——不弹模态框、不强制先做选择。所以这里是顶栏那颗药丸：
 * 默认值已经选好，想换才点开。
 *
 * 重点：新任务不再"先建会话再选组"，这里只是记下意图；真正落盘发生在首条消息。
 */

import { useEffect, useRef, useState } from "react";
import type { GroupMeta, GroupInput } from "./useSessions";
import { Icon } from "./icons";

type Props = {
  groups: GroupMeta[];
  value: string | null;
  onChange: (groupId: string) => void;
  onCreate: (input: GroupInput) => Promise<GroupMeta | null>;
  /** 分组目录（tooltip 用，让用户知道文件会落在哪） */
  onToast?: (msg: string) => void;
};

export default function DraftGroupPicker({ groups, value, onChange, onCreate, onToast }: Props) {
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) {
        setOpen(false);
        setCreating(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  const current = groups.find((g) => g.id === value) || null;

  async function submit() {
    const n = name.trim();
    if (!n || busy) return;
    setBusy(true);
    try {
      const g = await onCreate({ name: n });
      if (g) {
        onChange(g.id);
        setName("");
        setCreating(false);
        setOpen(false);
        onToast?.(`已新建分组「${g.name}」`);
      }
    } catch (e) {
      onToast?.(`新建分组失败：${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dgp" ref={box}>
      <button
        type="button"
        className={`ws-project as-btn${current ? "" : " muted"}`}
        title={current ? `产出文件会落在：${current.path}` : "还没有分组，发送时会建默认分组"}
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
      >
        <Icon name="folder" size={12} />
        {current?.name || "默认分组"}
        <Icon name="chevronDown" size={11} className="dgp-caret" />
      </button>

      {open && (
        <div className="dgp-menu" role="menu" aria-label="选择分组">
          <div className="dgp-cap">产出文件落在哪个分组</div>
          <div className="dgp-list">
            {groups.length === 0 && <div className="dgp-empty">还没有分组，下面新建一个</div>}
            {groups.map((g) => (
              <button
                key={g.id}
                type="button"
                role="menuitemradio"
                aria-checked={g.id === value}
                className={`dgp-row${g.id === value ? " on" : ""}`}
                onClick={() => { onChange(g.id); setOpen(false); }}
                title={g.path}
              >
                <Icon name="folder" size={13} />
                <span className="dgp-name">{g.name}</span>
                <span className="dgp-count">{g.taskCount}</span>
                {g.id === value && <Icon name="check" size={13} className="dgp-tick" />}
              </button>
            ))}
          </div>
          <div className="dgp-new">
            {creating ? (
              <div className="dgp-new-row">
                <input
                  autoFocus
                  value={name}
                  placeholder="分组名（同时是文件夹名）"
                  onChange={(e) => setName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void submit();
                    if (e.key === "Escape") { setCreating(false); setName(""); }
                  }}
                />
                <button type="button" className="zc-btn primary" disabled={!name.trim() || busy} onClick={submit}>
                  {busy ? "创建中…" : "创建"}
                </button>
              </div>
            ) : (
              <button type="button" className="dgp-new-btn" onClick={() => setCreating(true)}>
                <span className="dgp-plus">＋</span>
                新建分组
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
