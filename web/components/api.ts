const CHAT = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/chat";

export const API_BASE = CHAT.replace(/\/chat\/?$/, "");

export const API_URL = {
  chat: CHAT,
  sessions: `${API_BASE}/sessions`,
  session: (id: string) => `${API_BASE}/sessions/${encodeURIComponent(id)}`,
  messages: (id: string) => `${API_BASE}/sessions/${encodeURIComponent(id)}/messages`,
  status: `${API_BASE}/status`,
  settings: `${API_BASE}/settings`,
  automations: `${API_BASE}/automations`,
  tree: (path: string) => `${API_BASE}/files/tree?path=${encodeURIComponent(path)}`,
  recent: (depth = 4, limit = 300) => `${API_BASE}/files/recent?depth=${depth}&limit=${limit}`,
  read: (path: string, offset: number, limit: number) =>
    `${API_BASE}/files/read?path=${encodeURIComponent(path)}&offset=${offset}&limit=${limit}`,
};
