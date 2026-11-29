const CHAT = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/chat";

export const API_BASE = CHAT.replace(/\/chat\/?$/, "");

export const API_URL = {
  chat: CHAT,
  sessions: `${API_BASE}/sessions`,
  session: (id: string) => `${API_BASE}/sessions/${encodeURIComponent(id)}`,
  messages: (id: string) => `${API_BASE}/sessions/${encodeURIComponent(id)}/messages`,
  // 事件增量：断线/刷新后按 since=lastSeq 补齐这一轮已经发生的部分
  events: (id: string, since = 0) =>
    `${API_BASE}/sessions/${encodeURIComponent(id)}/events?since=${since}`,
  deliverables: (id: string) =>
    `${API_BASE}/sessions/${encodeURIComponent(id)}/deliverables`,
  context: (id: string) => `${API_BASE}/sessions/${encodeURIComponent(id)}/context`,
  tools: `${API_BASE}/tools`,
  groups: `${API_BASE}/groups`,
  group: (id: string) => `${API_BASE}/groups/${encodeURIComponent(id)}`,
  status: `${API_BASE}/status`,
  settings: `${API_BASE}/settings`,
  settingsSchema: `${API_BASE}/settings/schema`,
  // 三层记忆：global 不需要 ref，group 传 groupId，session 传 sessionId
  memory: (sessionId?: string, groupId?: string) => {
    const q = new URLSearchParams();
    if (sessionId) q.set("sessionId", sessionId);
    if (groupId) q.set("groupId", groupId);
    return `${API_BASE}/memory${q.size ? `?${q}` : ""}`;
  },
  memorySave: `${API_BASE}/memory`,
  automations: `${API_BASE}/automations`,
  fsDirs: (path = "") => `${API_BASE}/fs/dirs?path=${encodeURIComponent(path)}`,
  // root = 会话所属分组的文件夹；文件面板按分组取数，不是全机一个根
  tree: (path: string, root?: string) =>
    `${API_BASE}/files/tree?path=${encodeURIComponent(path)}${
      root ? `&root=${encodeURIComponent(root)}` : ""
    }`,
  recent: (root?: string, depth = 6, limit = 300) =>
    `${API_BASE}/files/recent?depth=${depth}&limit=${limit}${
      root ? `&root=${encodeURIComponent(root)}` : ""
    }`,
  read: (path: string, offset: number, limit: number, root?: string) =>
    `${API_BASE}/files/read?path=${encodeURIComponent(path)}&offset=${offset}&limit=${limit}${
      root ? `&root=${encodeURIComponent(root)}` : ""
    }`,
};

export type ToolSpec = {
  name: string;
  label: string;
  /** 6 类渲染意图：generic / terminal / diff / search / read / web */
  intent: "generic" | "terminal" | "diff" | "search" | "read" | "web" | string;
  hint: string;
  description: string;
};

export type ContextInfo = {
  tokens: number;
  budget: number;
  ratio: number;
  messages: number;
  spills?: { name: string; path: string; size: number; mtime: number }[];
  /** 压缩触发点（tokens）与配置值：页脚据此解释"什么时候会开始压缩" */
  triggerTokens?: number;
  compactAt?: number;
  strategy?: string;
  keepMessages?: number;
  /** 三层记忆本轮实际注入的 token 数 */
  memTokens?: number;
};

/** 后端参数 schema：设置页按它渲染，不在前端硬编码滑块 */
export type ParamSpec = {
  key: string;
  group: "memory" | "context" | "model" | string;
  kind: "bool" | "int" | "float" | "enum" | "text";
  label: string;
  desc?: string;
  min?: number;
  max?: number;
  step?: number;
  unit?: string;
  advanced?: boolean;
  options?: [string, string][];
};

export type MemoryLayer = {
  scope: "global" | "group" | "session";
  ref: string;
  text: string;
  chars: number;
  tokens: number;
  path: string | null;
  updatedAt: number | null;
  exists: boolean;
  enabled: boolean;
  limit: number;
  truncated: boolean;
  injected: string;
};

export type MemoryData = {
  session: { id: string; title: string } | null;
  group: { id: string; name: string; path: string } | null;
  layers: MemoryLayer[];
  effective: { text: string; tokens: number; chars: number };
  auto: { turnId: string; text: string; files: number; status: string; at?: number }[];
  values: Record<string, boolean | number | string>;
};
