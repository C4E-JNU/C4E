"use client";

import type { ReactNode } from "react";

/**
 * 一套自绘的线性图标（24 视框 / currentColor 描边 / 圆头圆角）。
 *
 * 为什么不用字符图标：之前导航栏和工具卡里用的是 ⚙ ◐ ◇ ⌘ ✦ ⚒ ◈ ◫ ⛨ ⊕ ▤ ▧ ⇄
 * 这批"排版符号"。它们属于不同 Unicode 区块，字体里没有时就掉成方框，
 * 有的从字体继承基线、有的自带内边距，16px 下永远对不齐；深色/浅色主题切换时
 * 也不跟 currentColor 走，还得逐个调 font-size。换成 SVG 之后尺寸、线宽、颜色
 * 全由 CSS 控制，语义在代码里也是一眼可见的（name="shield" 而不是 "⛨"）。
 *
 * 形状都是几何基本款，不依赖任何图标库，避免多一个运行时依赖和授权问题。
 */
export type IconName =
  | "sliders" | "theme" | "cpu" | "keyboard" | "sparkle" | "wrench"
  | "layers" | "frame" | "shield" | "globe" | "link" | "chart"
  | "chevronDown" | "chevronRight" | "chevronLeft" | "terminal" | "diff" | "search"
  | "file" | "dot" | "folder" | "close" | "copy" | "check"
  | "listTodo" | "paperclip" | "image" | "at" | "history" | "arrowDown" | "panel"
  | "book";

const PATHS: Record<IconName, ReactNode> = {
  // 常规设置：三条带滑块的横线
  sliders: (
    <>
      <path d="M4 7h9M17 7h3" />
      <circle cx="15" cy="7" r="2" />
      <path d="M4 12h4M12 12h8" />
      <circle cx="10" cy="12" r="2" />
      <path d="M4 17h11M19 17h1" />
      <circle cx="17" cy="17" r="2" />
    </>
  ),
  // 界面：半填充的圆（明暗各一半）
  theme: (
    <>
      <circle cx="12" cy="12" r="8" />
      <path d="M12 4a8 8 0 010 16z" fill="currentColor" stroke="none" />
    </>
  ),
  // 模型：芯片
  cpu: (
    <>
      <rect x="6" y="6" width="12" height="12" rx="2.5" />
      <rect x="10" y="10" width="4" height="4" rx="1" />
      <path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3" />
    </>
  ),
  // 快捷键：键盘
  keyboard: (
    <>
      <rect x="2.5" y="6.5" width="19" height="11" rx="2.5" />
      <path d="M6.5 10.5h.01M10 10.5h.01M13.5 10.5h.01M17 10.5h.01M8 14h8" />
    </>
  ),
  // 个性化：四角星
  sparkle: (
    <>
      <path d="M11 3.5l1.7 4.4 4.4 1.7-4.4 1.7-1.7 4.4-1.7-4.4L4.9 9.6l4.4-1.7z" />
      <path d="M18 15.5l.8 1.9 1.9.8-1.9.8-.8 1.9-.8-1.9-1.9-.8 1.9-.8z" />
    </>
  ),
  // 行为与工具：扳手
  wrench: (
    <path d="M15.6 4.4a4.6 4.6 0 00-5.9 5.9L4 16v4h4l5.7-5.7a4.6 4.6 0 005.9-5.9l-2.9 2.9-2.3-.6-.6-2.3z" />
  ),
  // 记忆：分层
  layers: (
    <>
      <path d="M12 3.5l8.5 4.4-8.5 4.4-8.5-4.4z" />
      <path d="M4 12.4l8 4.2 8-4.2" />
      <path d="M4 16.6l8 4.2 8-4.2" />
    </>
  ),
  // 侧边栏：左侧一列 + 主区（与顶栏「展开/收起面板」同一个形状，语义统一）
  panel: (
    <>
      <rect x="3" y="4" width="18" height="16" rx="2.5" />
      <path d="M9.5 4v16" />
    </>
  ),
  // 书本（XWiki / 知识库类入口）：摊开的两页 + 中缝
  book: (
    <>
      <path d="M12 6.2C10.4 4.9 8.3 4.2 6 4.2H3.5v13.6H6c2.3 0 4.4.7 6 2 1.6-1.3 3.7-2 6-2h2.5V4.2H18c-2.3 0-4.4.7-6 2z" />
      <path d="M12 6.2v13.6" />
    </>
  ),
  // 上下文：取景框
  frame: (
    <>
      <path d="M8 3.5H5.5a2 2 0 00-2 2V8M16 3.5h2.5a2 2 0 012 2V8M20.5 16v2.5a2 2 0 01-2 2H16M8 20.5H5.5a2 2 0 01-2-2V16" />
      <path d="M8 12h8" />
    </>
  ),
  // 权限：盾牌 + 勾
  shield: (
    <>
      <path d="M12 3l7 2.9v5.4c0 4.3-2.9 7.7-7 9.6-4.1-1.9-7-5.3-7-9.6V5.9z" />
      <path d="M9 11.9l2.2 2.2 4.2-4.2" />
    </>
  ),
  // 网页：地球
  globe: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M3.5 12h17" />
      <path d="M12 3.5c2.4 2.3 3.6 5.2 3.6 8.5s-1.2 6.2-3.6 8.5c-2.4-2.3-3.6-5.2-3.6-8.5S9.6 5.8 12 3.5z" />
    </>
  ),
  // MCP / 插件：链接
  link: (
    <>
      <path d="M10.2 13.8a3.6 3.6 0 005.1 0l2.9-2.9a3.6 3.6 0 00-5.1-5.1l-1 1" />
      <path d="M13.8 10.2a3.6 3.6 0 00-5.1 0L5.8 13a3.6 3.6 0 005.1 5.1l1-1" />
    </>
  ),
  // 统计：柱状
  chart: (
    <>
      <path d="M4.5 19v-5.5M10 19V5M15.5 19v-9M21 19v-3.5" />
      <path d="M2.5 21.5h19" />
    </>
  ),
  chevronDown: <path d="M6 9.5l6 6 6-6" />,
  chevronRight: <path d="M9.5 6l6 6-6 6" />,
  chevronLeft: <path d="M14.5 6l-6 6 6 6" />,
  // 终端
  terminal: (
    <>
      <path d="M4 6.5l5 5.5-5 5.5" />
      <path d="M12.5 17.5H20" />
    </>
  ),
  // 文件改动
  diff: (
    <>
      <path d="M14 3.5H7a2 2 0 00-2 2v13a2 2 0 002 2h10a2 2 0 002-2V8.5z" />
      <path d="M14 3.5v5h5" />
      <path d="M9 13h6M9 17h6" />
    </>
  ),
  search: (
    <>
      <circle cx="11" cy="11" r="6.5" />
      <path d="M16 16l4.5 4.5" />
    </>
  ),
  file: (
    <>
      <path d="M14 3.5H7a2 2 0 00-2 2v13a2 2 0 002 2h10a2 2 0 002-2V8.5z" />
      <path d="M14 3.5v5h5M9 13h6M9 17h4" />
    </>
  ),
  // 通用：圆环 + 实心点
  dot: (
    <>
      <circle cx="12" cy="12" r="7" />
      <circle cx="12" cy="12" r="2.2" fill="currentColor" stroke="none" />
    </>
  ),
  folder: (
    <path d="M3.5 7.5A2 2 0 015.5 5.5h3.6l2 2.4h7.4a2 2 0 012 2v7.6a2 2 0 01-2 2h-13a2 2 0 01-2-2z" />
  ),
  close: <path d="M6 6l12 12M18 6L6 18" />,
  copy: (
    <>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M15 6.5V6a2 2 0 00-2-2H6a2 2 0 00-2 2v7a2 2 0 002 2h.5" />
    </>
  ),
  check: <path d="M5 12.5l4.5 4.5L19 7" />,
  // 任务清单：带勾选项的列表
  listTodo: (
    <>
      <path d="M4 6.5l1.6 1.6L8.2 5.5" />
      <path d="M4 15l1.6 1.6L8.2 14" />
      <path d="M11.5 7h8.5M11.5 16h8.5" />
    </>
  ),
  // 上传附件：回形针
  paperclip: (
    <path d="M17.5 11l-6.2 6.2a4 4 0 01-5.7-5.7l7.6-7.6a2.7 2.7 0 013.8 3.8l-7.6 7.6a1.4 1.4 0 01-1.9-1.9l6.5-6.5" />
  ),
  // 图片附件：方框 + 山与太阳
  image: (
    <>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <circle cx="8.5" cy="9" r="1.5" />
      <path d="M4 17l4.5-4.5 3 3 3.5-3.5L20 17" />
    </>
  ),
  // 引用工作区文件：@（输入框左侧那颗药丸，之前渲染成空白圆角块）
  at: (
    <>
      <circle cx="12" cy="12" r="3.6" />
      <path d="M15.6 12v1.4a2.6 2.6 0 0 0 5.2 0V12a8.8 8.8 0 1 0-3.3 6.9" />
    </>
  ),
  // 对话历史：时钟 + 回卷箭头
  history: (
    <>
      <path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1" />
      <path d="M3.5 4.5v4.2h4.2" />
      <path d="M12 8v4.4l3 1.8" />
    </>
  ),
  arrowDown: <path d="M12 5v14M6 13l6 6 6-6" />,
};

export function Icon({
  name,
  size = 16,
  className,
  strokeWidth = 1.7,
}: {
  name: IconName;
  size?: number;
  className?: string;
  strokeWidth?: number;
}) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
      focusable="false"
    >
      {PATHS[name]}
    </svg>
  );
}
