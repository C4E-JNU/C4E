"use client";

/**
 * 前端本地偏好（localStorage）——只放真正的 UI 偏好（主题/字号）。
 *
 * 2026-12-01 清理：原 SettingsModal.tsx 是从未渲染的死组件（设置已改为
 * 全屏 SettingsPage），但 loadSettings/DEFAULT_SETTINGS 还被引用，所以把
 * 这三个导出迁到这里，死组件本体删除。模型与权限的真正状态在服务端
 * （/api/settings），不在这里。
 *
 * 主题为什么分两个维度（2026-12-01 用户要求：参考旧项目 C4EAI 丰富主题色）
 * ---------------------------------------------------------------------
 * 主流只有明暗两档：ZCode 是 `.dark` 类切换，dsh 没有主题，VS Code / GitHub
 * 这类产品才是"明暗 × 色相"两个维度。**多主题是我们的特化**，不是照抄主流。
 *
 * 做成两个维度而不是十套写死的主题，理由是可维护：
 * - 明暗（`data-theme`）负责底色与文字，一套 token 管全部组件；
 * - 强调色（`data-accent`）只覆盖 primary/brand/icon-blue/link 这几个变量。
 * 两者正交 → 6 个色相 × 2 个明暗 = 12 种组合，CSS 只有 12 条短规则；
 * 写死 10 套要么重复 10 遍底色，要么改了底色忘了改强调，必然漏。
 *
 * 色值全部来自旧项目 C4EAI 的 css/variables.css（`--primary` / `--secondary`
 * 那组），取其在浅色与深色下各自可读的版本——不是新编的色号。
 */

/** 强调色（色相）。`mono` 是 ZCode 原生的黑白，保持默认。 */
export type Accent = "mono" | "emerald" | "amber" | "indigo" | "sakura" | "violet" | "sky" | "cyber";

export type AccentDef = {
  id: Accent;
  label: string;
  /** 色板圆点用的代表色（浅色模式下实际生效的那个） */
  dot: string;
  /** 浅色模式底色预览（色卡上半，2026-12-02 主题升级为成套底色） */
  bgLight: string;
  /** 深色模式底色预览（色卡下半） */
  bgDark: string;
  /** 来源：旧项目里的哪套主题 */
  from: string;
};

export const ACCENTS: AccentDef[] = [
  { id: "mono", label: "黑白", dot: "#0d0d0d", bgLight: "#f8f8f8", bgDark: "#161616", from: "ZCode 原生" },
  { id: "emerald", label: "翠绿", dot: "#047857", bgLight: "#f3f7f4", bgDark: "#0e1512", from: "theme-emerald" },
  { id: "amber", label: "琥珀", dot: "#b45309", bgLight: "#fbf6ea", bgDark: "#17130d", from: "theme-warm（护眼暖底）" },
  { id: "indigo", label: "靛蓝", dot: "#4f46e5", bgLight: "#f4f5fa", bgDark: "#11121c", from: "默认主题 / theme-midnight" },
  { id: "sakura", label: "樱花", dot: "#db2777", bgLight: "#faf4f6", bgDark: "#171013", from: "theme-pink" },
  { id: "violet", label: "梦境紫", dot: "#7c3aed", bgLight: "#f6f4fa", bgDark: "#131019", from: "theme-macaron-violet" },
  { id: "sky", label: "晴空", dot: "#0ea5e9", bgLight: "#f1f7fa", bgDark: "#0d1418", from: "theme-macaron-blue" },
  { id: "cyber", label: "赛博青", dot: "#0e7490", bgLight: "#eef5f6", bgDark: "#0a1214", from: "theme-cyber" },
];

export type Settings = {
  theme: "light" | "dark";
  accent: Accent;
  fontScale: number;
  model: string;
  permission: "full" | "ask";
  /**
   * 固定在工作区左侧的栏目 id（用户特化，2026-12-01）。
   * 主流侧栏是写死的几项；这里让用户自己选进主界面的入口。
   * 存服务端 settings 表（键名不在运行时参数 SCHEMA 里，走 db.save_settings 原样保存），
   * 换设备也跟人走。
   */
  navPinned: string[];
};

const KEY = "c4e.settings.v1";
export const DEFAULT_SETTINGS: Settings = {
  // model 只留着兼容旧的 localStorage 结构，界面不再用它（真状态在 /api/status）
  theme: "light", accent: "mono", fontScale: 1, model: "", permission: "full",
  navPinned: ["automations", "mcp", "memory"],
};

export function loadSettings(): Settings {
  if (typeof window === "undefined") return DEFAULT_SETTINGS;
  try {
    const raw = localStorage.getItem(KEY);
    return raw ? { ...DEFAULT_SETTINGS, ...JSON.parse(raw) } : DEFAULT_SETTINGS;
  } catch { return DEFAULT_SETTINGS; }
}

/**
 * 把偏好写到 `<html>` 上。**所有地方都走这一个函数**——之前 data-theme 在
 * Workspace 与 SettingsPage 里各写两遍，加个 accent 就得改四处，漏一处就是
 * "设置里换了颜色、刷新后变回去"。
 */
export function applyTheme(s: Pick<Settings, "theme" | "accent" | "fontScale">): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  root.setAttribute("data-theme", s.theme || "light");
  // 默认色相不写属性，让 CSS 里 ZCode 原生 token 原样生效
  if (s.accent && s.accent !== "mono") root.setAttribute("data-accent", s.accent);
  else root.removeAttribute("data-accent");
  root.style.setProperty("--font-scale", String(s.fontScale || 1));
}
