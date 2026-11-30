"use client";

/**
 * 任务（会话）+ 分组（= 项目文件夹）状态：唯一真相源在后端 SQLite。
 *
 * 分组对照：
 * - ZCode：task_groups + task_group_members（成员记 workspace_path）
 * - Cursor / Claude Code：一个会话绑一个工作目录
 * 这里合并成"分组有名字也有目录，会话继承目录"——所以会话一定要有 groupId。
 *
 * 只保留一个本地键：当前选中的任务 id，这是纯 UI 偏好，不必上云。
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { API_URL } from "./api";

export type SessionMeta = {
  id: string;
  title: string;
  /** 所属分组（项目文件夹）。历史数据可能为 null（被移出分组） */
  groupId?: string | null;
  workspace?: string | null;
  pinned: boolean;
  /** 全局置顶序：越小越靠前，null 表示未置顶 */
  pinOrder?: number | null;
  archived: boolean;
  created: number;
  updated: number;
  /** 运行中标记（服务端 running_turns 回填） */
  running?: boolean;
  runningSince?: number;
};

export type GroupMeta = {
  id: string;
  name: string;
  /** 分组绑定的文件夹绝对路径 */
  path: string;
  color: string;
  pinned: boolean;
  pinOrder?: number | null;
  order: number;
  taskCount: number;
  created: number;
  updated: number;
};

export type GroupInput = { name: string; path?: string };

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

/** 首次加载的重试：后端刚重启时前端不应该永久停在空态 */
async function withRetry<T>(fn: () => Promise<T>, attempts = 5, delay = 700): Promise<T> {
  let last: unknown;
  for (let i = 0; i < attempts; i += 1) {
    try {
      return await fn();
    } catch (e) {
      last = e;
      await new Promise((r) => setTimeout(r, delay * (i + 1)));
    }
  }
  throw last;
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
  const [groups, setGroups] = useState<GroupMeta[]>([]);
  const [root, setRoot] = useState("");
  const [activeId, setActiveId] = useState("");
  const [ready, setReady] = useState(false);
  /** 连不上后端：侧栏要给出可操作提示，而不是"还没有任务" */
  const [offline, setOffline] = useState(false);

  const refresh = useCallback(async () => {
    const [a, b, g] = await Promise.all([
      jsonFetch<{ sessions: SessionMeta[] }>(`${API_URL.sessions}?archived=0`),
      jsonFetch<{ sessions: SessionMeta[] }>(`${API_URL.sessions}?archived=1`),
      jsonFetch<{ groups: GroupMeta[]; root: string }>(API_URL.groups),
    ]);
    setSessions(a.sessions);
    setArchived(b.sessions);
    setGroups(g.groups);
    setRoot(g.root || "");
    setOffline(false);
    return a.sessions;
  }, []);

  /** 新建分组：不传 path 时后端在默认工作区下建同名文件夹 */
  const createGroup = useCallback(async (input: GroupInput): Promise<GroupMeta> => {
    const group = await jsonFetch<GroupMeta>(API_URL.groups, {
      method: "POST",
      body: JSON.stringify(input),
    });
    setGroups((prev) => [...prev, group]);
    return group;
  }, []);

  /** 新建任务必须落在分组里——这是产品规则，不是可选项 */
  const create = useCallback(
    async (groupId: string, title?: string): Promise<string> => {
      if (!groupId) throw new Error("新建任务必须先选择分组");
      const meta = await jsonFetch<SessionMeta>(API_URL.sessions, {
        method: "POST",
        body: JSON.stringify({ title: title || "新任务", groupId }),
      });
      setSessions((prev) => [meta, ...prev]);
      setGroups((prev) =>
        prev.map((g) => (g.id === groupId ? { ...g, taskCount: g.taskCount + 1 } : g)),
      );
      setActiveId(meta.id);
      localStorage.setItem(ACTIVE, meta.id);
      return meta.id;
    },
    [],
  );

  const updateGroup = useCallback(
    async (id: string, body: Partial<GroupInput> & { pinned?: boolean; color?: string }) => {
      const group = await jsonFetch<GroupMeta>(API_URL.group(id), {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      setGroups((prev) => prev.map((g) => (g.id === id ? group : g)));
      await refresh();
      return group;
    },
    [refresh],
  );

  const removeGroup = useCallback(
    async (id: string) => {
      const res = await jsonFetch<{ movedTasks: number }>(API_URL.group(id), {
        method: "DELETE",
      });
      await refresh();
      return res.movedTasks ?? 0;
    },
    [refresh],
  );

  // 首次进入：拉列表，恢复上次选中的任务。没有任务就停在草稿页，
  // 首条消息发出时才落一条会话记录（不偷偷建无名空会话）。
  // 后端刚重启时连不上要重试，否则侧栏会永久停在"还没有任务"。
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const list = await withRetry(refresh, 5, 700);
        if (!alive) return;
        const saved = localStorage.getItem(ACTIVE);
        const pick = list.find((s) => s.id === saved) || list[0];
        if (pick) {
          setActiveId(pick.id);
          localStorage.setItem(ACTIVE, pick.id);
        }
      } catch {
        if (alive) setOffline(true);
      } finally {
        if (alive) setReady(true);
      }
    })();
    // 网络恢复 / 切回标签页时补一次，避免用户手动刷新
    const onWake = () => {
      void refresh().catch(() => setOffline(true));
    };
    window.addEventListener("online", onWake);
    document.addEventListener("visibilitychange", onWake);
    return () => {
      alive = false;
      window.removeEventListener("online", onWake);
      document.removeEventListener("visibilitychange", onWake);
    };
  }, [refresh]);

  const activate = useCallback((id: string) => {
    setActiveId(id);
    localStorage.setItem(ACTIVE, id);
  }, []);

  /** 回到"新任务"草稿页：只清内存里的选中项，不动 localStorage——
   *  下次刷新还能回到上次真正看过的任务，而不是又被空草稿顶掉。 */
  const clearActive = useCallback(() => setActiveId(""), []);

  const patch = useCallback(
    async (
      id: string,
      body: Partial<Pick<SessionMeta, "title" | "pinned" | "archived">> & { force?: boolean },
    ) => {
      return jsonFetch<SessionMeta>(`${API_URL.sessions}/${id}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      });
    },
    [],
  );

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

  const moveToGroup = useCallback(
    async (id: string, groupId: string) => {
      await jsonFetch<SessionMeta>(`${API_URL.sessions}/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ groupId }),
      });
      await refresh();
    },
    [refresh],
  );

  const archive = useCallback(
    async (id: string, value = true, force = false) => {
      // 服务端在"这一轮还在跑"时回 409；调用方确认后再带 force 重试
      await patch(id, { archived: value, force });
      const list = await refresh();
      setActiveId((cur) => {
        if (cur !== id) return cur;
        const next = value ? list[0]?.id || "" : id;
        if (next) localStorage.setItem(ACTIVE, next);
        return next;
      });
    },
    [patch, refresh],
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
    },
    [refresh],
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

  const activeSession = useMemo(
    () => [...sessions, ...archived].find((s) => s.id === activeId) || null,
    [sessions, archived, activeId],
  );

  /** 当前任务所属分组：右侧文件面板、头部路径都以它为准 */
  const activeGroup = useMemo(
    () => groups.find((g) => g.id === activeSession?.groupId) || null,
    [groups, activeSession],
  );

  return {
    sessions,
    archived,
    groups,
    root,
    activeId,
    activeSession,
    activeGroup,
    ready,
    offline,
    create,
    createGroup,
    updateGroup,
    removeGroup,
    activate,
    clearActive,
    rename,
    pin,
    moveToGroup,
    archive,
    remove,
    restore,
    touch,
    refresh,
    timeLabel,
  };
}
