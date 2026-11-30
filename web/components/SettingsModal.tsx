"use client";

import { useEffect, useState } from "react";

type Props = { open: boolean; onClose: () => void; onToast: (msg: string) => void };

export type Settings = {
  theme: "light" | "dark";
  fontScale: number;
  model: string;
  permission: "full" | "ask";
};

const KEY = "c4e.settings.v1";
export const DEFAULT_SETTINGS: Settings = {
  theme: "light", fontScale: 1, model: "deepseek-chat", permission: "full",
};

export function loadSettings(): Settings {
  if (typeof window === "undefined") return DEFAULT_SETTINGS;
  try {
    const raw = localStorage.getItem(KEY);
    return raw ? { ...DEFAULT_SETTINGS, ...JSON.parse(raw) } : DEFAULT_SETTINGS;
  } catch { return DEFAULT_SETTINGS; }
}

function applySettings(s: Settings) {
  document.documentElement.setAttribute("data-theme", s.theme);
  document.documentElement.style.setProperty("--font-scale", String(s.fontScale));
}

export default function SettingsModal({ open, onClose, onToast }: Props) {
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS);

  useEffect(() => { setSettings(loadSettings()); }, [open]);

  function update(patch: Partial<Settings>) {
    const next = { ...settings, ...patch };
    setSettings(next);
    localStorage.setItem(KEY, JSON.stringify(next));
    applySettings(next);
  }

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="settings-mask" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="settings-card">
        <div className="settings-head">
          <h2>设置</h2>
          <button className="icon-btn" onClick={onClose} title="关闭">×</button>
        </div>
        <div className="settings-body">
          <div className="setting-row">
            <div className="setting-info"><b>主题</b><small>浅色 / 深色，随会话保存</small></div>
            <div className="segmented">
              <button className={settings.theme === "light" ? "on" : ""} onClick={() => update({ theme: "light" })}>浅色</button>
              <button className={settings.theme === "dark" ? "on" : ""} onClick={() => update({ theme: "dark" })}>深色</button>
            </div>
          </div>

          <div className="setting-row">
            <div className="setting-info"><b>字体大小</b><small>界面文字缩放比例</small></div>
            <div className="segmented">
              {[0.9, 1, 1.1, 1.2].map((v) => (
                <button key={v} className={settings.fontScale === v ? "on" : ""} onClick={() => update({ fontScale: v })}>
                  {v === 0.9 ? "小" : v === 1 ? "标准" : v === 1.1 ? "大" : "特大"}
                </button>
              ))}
            </div>
          </div>

          <div className="setting-row">
            <div className="setting-info"><b>模型</b><small>当前对话使用的模型</small></div>
            <select className="settings-select" value={settings.model}
              onChange={(e) => { update({ model: e.target.value }); onToast("模型已切换（示例；实际由后端决定）"); }}>
              <option value="deepseek-chat">DeepSeek · deepseek-chat</option>
              <option value="deepseek-v4.1-flash">DeepSeek · v4.1-flash（多模态）</option>
              <option value="deepseek-reasoner">DeepSeek · deepseek-reasoner</option>
            </select>
          </div>

          <div className="setting-row">
            <div className="setting-info"><b>工具权限</b><small>工具调用是否需要逐次确认</small></div>
            <button className={`toggle${settings.permission === "full" ? " on" : ""}`}
              onClick={() => update({ permission: settings.permission === "full" ? "ask" : "full" })}
              aria-label="切换权限" />
          </div>

          <div className="setting-row">
            <div className="setting-info"><b>存储</b><small>SQLite (WAL) · 会话落盘不丢</small></div>
            <span className="fold-tag">本地</span>
          </div>
        </div>
      </div>
    </div>
  );
}
