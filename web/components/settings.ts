"use client";

/**
 * 前端本地偏好（localStorage）——只放真正的 UI 偏好（主题/字号）。
 *
 * 2026-12-01 清理：原 SettingsModal.tsx 是从未被渲染的死组件（设置已改为
 * 全屏 SettingsPage），但 loadSettings/DEFAULT_SETTINGS 还被引用，所以把
 * 这三个导出迁到这里，死组件本体删除。模型与权限的真正状态在服务端
 * （/api/settings），不在这里。
 */

export type Settings = {
  theme: "light" | "dark";
  fontScale: number;
  model: string;
  permission: "full" | "ask";
};

const KEY = "c4e.settings.v1";
export const DEFAULT_SETTINGS: Settings = {
  // model 只留着兼容旧的 localStorage 结构，界面不再用它（真状态在 /api/status）
  theme: "light", fontScale: 1, model: "", permission: "full",
};

export function loadSettings(): Settings {
  if (typeof window === "undefined") return DEFAULT_SETTINGS;
  try {
    const raw = localStorage.getItem(KEY);
    return raw ? { ...DEFAULT_SETTINGS, ...JSON.parse(raw) } : DEFAULT_SETTINGS;
  } catch { return DEFAULT_SETTINGS; }
}
