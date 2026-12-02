"use client";

/**
 * 设置页的栏目表。
 *
 * 为什么单独一个文件（2026-12-01）：左侧栏的「快速入口」也要用同一份
 * id / 图标 / 名称——用户在设置里可以把任意栏目钉到左侧栏，两处必须共用
 * 一张表。否则加一个设置栏目就要记着改两处，漏一处就是"设置里有、左侧点不开"。
 *
 * 主流对照：WorkBuddy / ZCode 的侧栏是**固定**的几项（新任务、搜索、插件…），
 * 不给用户改。「哪些栏目能钉到左侧栏」是**用户特化**（2026-12-01 用户要求），
 * 不是照抄主流；实现上仍然走主流那套"设置存服务端 + 广播即时生效"。
 */

import type { IconName } from "./icons";

export type SettingsSection =
  | "general" | "appearance" | "nav" | "models" | "shortcuts"
  | "personalization" | "behavior" | "subagents" | "tools" | "skills" | "workflows" | "loop"
  | "memory" | "context" | "permissions" | "web" | "xwiki" | "tunnel"
  | "automations" | "mcp" | "hooks" | "usage";

export type SettingsItem = {
  id: SettingsSection;
  label: string;
  icon: IconName;
  desc: string;
  group: string;
};

export const SETTINGS_ITEMS: SettingsItem[] = [
  { id: "general", label: "常规", icon: "sliders", desc: "语言、数据目录、更新与通知", group: "基础设置" },
  { id: "appearance", label: "界面", icon: "theme", desc: "主题、字号、消息展示", group: "基础设置" },
  { id: "nav", label: "侧边栏", icon: "panel", desc: "选哪些栏目固定在工作区左侧，点一下直达", group: "基础设置" },
  { id: "models", label: "模型设置", icon: "cpu", desc: "模型供应商、凭据与可用模型", group: "基础设置" },
  { id: "shortcuts", label: "键盘快捷键", icon: "keyboard", desc: "命令与按键绑定", group: "基础设置" },

  { id: "personalization", label: "个性化", icon: "sparkle", desc: "助手风格与自定义指令", group: "Agent 能力" },
  { id: "behavior", label: "行为与工具", icon: "wrench", desc: "工具策略、提问与思考展示", group: "Agent 能力" },
  { id: "subagents", label: "子智能体", icon: "sparkle", desc: "代理清单：提示词、工具边界、模型与步数上限", group: "Agent 能力" },
  { id: "tools", label: "工具", icon: "terminal", desc: "开关任意工具，或写一个自己的命令行工具", group: "Agent 能力" },
  { id: "skills", label: "技能", icon: "layers", desc: "新建 / 编辑 / 删除 SKILL.md 说明书", group: "Agent 能力" },
  { id: "workflows", label: "工作流", icon: "chart", desc: "把几步子智能体任务串成一条可重跑的流水线", group: "Agent 能力" },
  { id: "loop", label: "内核与循环", icon: "cpu", desc: "单轮步数上限；换 Loop 需要改内核（见说明）", group: "Agent 能力" },
  { id: "memory", label: "记忆", icon: "layers", desc: "全局 / 组内 / 单次对话三层记忆，可读可改", group: "Agent 能力" },
  { id: "context", label: "上下文与压缩", icon: "frame", desc: "窗口预算、压缩方式、大结果落盘", group: "Agent 能力" },
  { id: "permissions", label: "权限与沙箱", icon: "shield", desc: "只读 / 工作区写入 / 完全访问，审批与命令拒绝列表", group: "Agent 能力" },
  { id: "web", label: "搜索与网页", icon: "globe", desc: "搜索提供方、来源数量、抓取边界", group: "Agent 能力" },
  { id: "xwiki", label: "XWiki", icon: "book", desc: "实验室 Wiki 的地址与账号；配置后智能体可查可写", group: "Agent 能力" },
  { id: "tunnel", label: "远程访问", icon: "globe", desc: "frp 隧道：把本机服务映射到实验室服务器固定端口，手机/组内可访问", group: "Agent 能力" },
  { id: "automations", label: "自动化", icon: "sparkle", desc: "定时任务：按时间自动跑一轮，结果出现在任务列表", group: "Agent 能力" },
  { id: "mcp", label: "插件与 MCP", icon: "link", desc: "接入外部 MCP 服务器，工具自动出现在对话里", group: "Agent 能力" },
  { id: "hooks", label: "Hooks 钩子", icon: "wrench", desc: "会话与工具事件上挂自定义命令，项目级需审阅信任", group: "Agent 能力" },

  { id: "usage", label: "使用统计", icon: "chart", desc: "请求、工具调用与额度", group: "数据与统计" },
];

/** 左侧栏默认钉住的三个入口：和改版前的固定顺序一致，升级后观感不变 */
export const DEFAULT_NAV_PINNED: string[] = ["automations", "mcp", "memory"];

/** id → 栏目。左侧栏渲染时按 pinned 顺序查这张表，查不到的直接跳过（旧配置容错） */
export const SECTION_BY_ID: Record<string, SettingsItem> = Object.fromEntries(
  SETTINGS_ITEMS.map((i) => [i.id, i]),
);

/** 可钉到左侧栏的栏目：排除「侧边栏」自己（点了会进入正在看的这一页） */
export const PINNABLE: SettingsItem[] = SETTINGS_ITEMS.filter((i) => i.id !== "nav");
