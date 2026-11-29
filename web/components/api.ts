const CHAT = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/chat";

export const API_BASE = CHAT.replace(/\/chat\/?$/, "");

export const API_URL = {
  chat: CHAT,
  sessions: `${API_BASE}/sessions`,
  status: `${API_BASE}/status`,
  tree: (path: string) => `${API_BASE}/files/tree?path=${encodeURIComponent(path)}`,
  read: (path: string, offset: number, limit: number) =>
    `${API_BASE}/files/read?path=${encodeURIComponent(path)}&offset=${offset}&limit=${limit}`,
};
