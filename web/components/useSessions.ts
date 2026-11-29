"use client";

/**
 * 任务（会话）状态：唯一真相源在后端 SQLite。
 *
 * 之前用 localStorage，刷新换设备就丢，置顶/归档/未读也没地方放。
 * ZCode 的做法（services/.../tasksDatabase/schema-v1.ts）是把 tasks 建表，
 * 前端只读后端投影——这里对齐同一条路线。
 *
 * 只保留一个本地键：当前选中的任务 id，这是纯 UI 偏好，不必上云。
 */

import { useCallback, useEffect, useState } from "react";
import { API_URL } from "./api";

export type SessionMeta = {
  id: string;
  title: string;
  pinned: boolean;
  archived: boolean;
  created: number;
  updated: number;
  /** 运行中标记，后续由 SSE 心跳/状态接口回填 */
  running?: boolean;
};

const ACTIVE = "c4e.active.v2";

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return (await res.json()) as T;
}

export function timeLabel(ts: number): string {
  const diff = Date.now() - ts;
  const m = Math.floor(diff / 60000);
  if (m < 1) return "刚刚";
  if (m < 60) return `${m}分钟前`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}小时前`;
  const d = Math.floor(h / 24);
  if (d < 7) return `${d}天前`;
  return new Date(ts).toLocaleDateString("zh-CN");
}

export function useSessions() {
  const [sessions, setSessions] = useState<SessionMeta[]>([]);
  const [archived, setArchived] = useState<SessionMeta[]>([]);
  const [activeId, setActiveId] = useState("");
  const [ready, setReady] = useState(false);

  const refresh = useCallback(async () => {
    const [a, b] = await Promise.all([
      jsonFetch<{ sessions: SessionMeta[] }>(`${API_URL.sessions}?archived=0`),
      jsonFetch<{ sessions: SessionMeta[] }>(`${API_URL.sessions}?archived=1`),
    ]);
    setSessions(a.sessions);
    setArchived(b.sessions);
    return a.sessions;
  }, []);

  const create = useCallback(async (title?: string): Promise<string> => {
    const meta = await jsonFetch<SessionMeta>(API_URL.sessions, {
      method: "POST",
      body: JSON.stringify({ title: title || "新任务" }),
    });
    setSessions((prev) => [meta, ...prev]);
    setActiveId(meta.id);
    localStorage.setItem(ACTIVE, meta.id);
    return meta.id;
  }, []);

  // 首次进入：拉列表，恢复上次选中的任务；一个都没有就建一个（对应 ZCode 的新任务态）
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const list = await refresh();
        if (!alive) return;
        const saved = localStorage.getItem(ACTIVE);
        const pick = list.find((s) => s.id === saved) || list[0];
        if (pick) {
          setActiveId(pick.id);
          localStorage.setItem(ACTIVE, pick.id);
        } else {
          await create();
        }
      } catch {
        /* 后端没起来时保持空态，不阻塞页面 */
      } finally {
        if (alive) setReady(true);
      }
    })();
    return () => {
      alive = false;
    };
  }, [refresh, create]);

  const activate = useCallback((id: string) => {
    setActiveId(id);
    localStorage.setItem(ACTIVE, id);
  }, []);

  const patch = useCallback(async (id: string, body: Partial<Pick<SessionMeta, "title" | "pinned" | "archived">>) => {
    const meta = await jsonFetch<SessionMeta>(`${API_URL.sessions}/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    return meta;
  }, []);

  const rename = useCallback(
    async (id: string, title: string) => {
      setSessions((prev) => prev.map((s) => (s.id === id ? { ...s, title } : s)));
      try {
        await patch(id, { title });
      } finally {
        await refresh();
      }
    },
    [patch, refresh],
  );

  const pin = useCallback(
    async (id: string, pinned: boolean) => {
      await patch(id, { pinned });
      await refresh();
    },
    [patch, refresh],
  );

  const archive = useCallback(
    async (id: string, value = true) => {
      await patch(id, { archived: value });
      const list = await refresh();
      setActiveId((cur) => {
        if (cur !== id) return cur;
        const next = value ? list[0]?.id || "" : id;
        if (next) localStorage.setItem(ACTIVE, next);
        return next;
      });
      // 全部归档后给一个空白任务，避免主区无会话可渲染
      if (value && list.length === 0) await create();
    },
    [patch, refresh, create],
  );

  const remove = useCallback(
    async (id: string) => {
      await jsonFetch(`${API_URL.sessions}/${id}`, { method: "DELETE" });
      const list = await refresh();
      setActiveId((cur) => {
        if (cur !== id) return cur;
        const next = list[0]?.id || "";
        if (next) localStorage.setItem(ACTIVE, next);
        return next;
      });
      if (list.length === 0) await create();
    },
    [refresh, create],
  );

  const restore = useCallback(
    async (id: string) => {
      await jsonFetch(`${API_URL.sessions}/${id}/restore`, { method: "POST" });
      await refresh();
      activate(id);
    },
    [refresh, activate],
  );

  /** 首条消息先把标题打在界面上，等这一轮结束由服务端定稿。 */
  const touch = useCallback((id: string, title?: string) => {
    if (!title) return;
    setSessions((prev) =>
      prev.map((s) =>
        s.id === id && (s.title === "新任务" || s.title === "新会话")
          ? { ...s, title: title.slice(0, 40), updated: Date.now() }
          : s,
      ),
    );
  }, []);

  return {
    sessions,
    archived,
    activeId,
    ready,
    create,
    activate,
    rename,
    pin,
    archive,
    remove,
    restore,
    touch,
    refresh,
    timeLabel,
  };
}
