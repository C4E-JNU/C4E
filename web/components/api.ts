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
};
