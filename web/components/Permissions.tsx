"use client";

import { useEffect, useRef, useState } from "react";
import { API_URL } from "./api";
import type { Approval, PermissionPreset, PermissionState } from "./api";
import { Icon } from "./icons";

/**
 * 权限选择器：与 DSH / Claude Code 的 Permissions 选择器同语义。
 *
 * 三项预设 = 两种独立设置的组合：
 *   只读          → read-only          + ask
 *   工作区写入     → workspace-write     + ask
 *   完全访问       → danger-full-access + never
 * 所以界面上只给人一个选择，不要求他理解"沙箱"和"审批"是两个旋钮。
 * 自定义组合（比如 workspace-write + never）从设置页生效后显示为「自定义」。
 */
export function PermissionPicker({
  value,
  disabled,
  onChange,
}: {
  value: PermissionState | null;
  disabled?: boolean;
  onChange: (mode: PermissionPreset["mode"], approval: PermissionPreset["approval"]) => void;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  const presets = value?.presets ?? [];
  const current = presets.find((p) => p.mode === value?.mode && p.approval === value?.approval);
  // 自定义组合也要说清楚"边界 + 是否询问"，只写"自定义"等于没说
  const MODE_NAME: Record<string, string> = {
    "read-only": "只读",
    "workspace-write": "工作区写入",
    "danger-full-access": "完全访问",
  };
  const label = current?.name ?? (value
    ? `${MODE_NAME[value.mode] || value.mode} · ${value.approval === "ask" ? "询问" : "不询问"}`
    : "权限");
  const danger = value?.mode === "danger-full-access";

  return (
    <div className="perm-pick" ref={box}>
      <button
        type="button"
        className={`pill perm-pill${danger ? " danger" : ""}`}
        title={current?.desc || "选择这一步允许 Agent 做什么"}
        disabled={disabled || !value}
        onClick={() => setOpen((v) => !v)}
      >
        <span className={`perm-dot ${value?.mode || "workspace-write"}`} />
        {label}
        <Icon name="chevronDown" size={11} className="pill-caret" />
      </button>
      {open && (
        <div className="perm-menu" role="menu">
          <div className="perm-menu-head">这个任务允许 Agent 做什么</div>
          {presets.map((p) => (
            <button
              key={p.mode}
              className={`perm-item${p.mode === value?.mode && p.approval === value?.approval ? " on" : ""}`}
              onClick={() => {
                onChange(p.mode, p.approval);
                setOpen(false);
              }}
            >
              <span className={`perm-dot ${p.mode}`} />
              <span className="perm-txt">
                <b>{p.name}</b>
                <small>{p.desc}</small>
              </span>
            </button>
          ))}
          <div className="perm-menu-foot">
            改完立即生效；正在跑的这一轮会重新判定下一次工具调用。
          </div>
        </div>
      )}
    </div>
  );
}

/** 审批卡：工具被拦下时出现在输入框上方，允许一次 / 本会话总是允许 / 拒绝 */
export function ApprovalDock({
  item,
  onDecide,
  busy,
}: {
  item: Approval;
  onDecide: (id: string, decision: "allow-once" | "allow-session" | "deny") => void;
  busy?: boolean;
}) {
  const [left, setLeft] = useState(Math.max(0, Math.round((item.expiresAt - Date.now()) / 1000)));
  const [sending, setSending] = useState(false);

  useEffect(() => {
    const t = window.setInterval(() => {
      setLeft(Math.max(0, Math.round((item.expiresAt - Date.now()) / 1000)));
    }, 1000);
    return () => window.clearInterval(t);
  }, [item.expiresAt]);

  const args = Object.entries(item.args || {});
  const primary = item.tool === "shell_run" ? item.args.command : item.args.path || "";

  async function decide(decision: "allow-once" | "allow-session" | "deny") {
    setSending(true);
    try {
      await onDecide(item.id, decision);
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="approval-dock" role="alertdialog" aria-label="需要授权">
      <div className="ap-head">
        <span className="ap-badge">需要授权</span>
        <b>{toolLabel(item.tool)}</b>
        <span className="ap-reason">{item.reason}</span>
        <span className="ap-left" title="超时按拒绝处理">{left}s</span>
      </div>
      {primary && <pre className="ap-cmd">{String(primary).slice(0, 600)}</pre>}
      {args.length > 0 && !primary && (
        <div className="ap-args">
          {args.slice(0, 4).map(([k, v]) => (
            <span key={k}>
              <i>{k}</i>
              {String(v).slice(0, 120)}
            </span>
          ))}
        </div>
      )}
      <div className="ap-actions">
        <button className="zc-btn primary" disabled={sending || left === 0} onClick={() => decide("allow-once")}>
          允许一次
        </button>
        <button className="zc-btn" disabled={sending || left === 0} onClick={() => decide("allow-session")}>
          本会话总是允许 {toolLabel(item.tool)}
        </button>
        <button className="zc-btn danger" disabled={sending} onClick={() => decide("deny")}>
          拒绝
        </button>
        <span className="ap-hint">
          {busy ? "Agent 正在等待你的决定" : "没有等到的授权会在超时后自动拒绝"}
        </span>
      </div>
    </div>
  );
}

const LABELS: Record<string, string> = {
  shell_run: "执行命令",
  code_run_python: "运行代码",
  files_write: "写入文件",
  files_edit: "修改文件",
  web_fetch: "抓取网页",
  web_search: "搜索网页",
};

export function toolLabel(name: string): string {
  return LABELS[name] || name;
}
