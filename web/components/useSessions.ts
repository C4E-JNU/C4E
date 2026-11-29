"use client";

import { useCallback, useEffect, useState } from "react";

export type SessionMeta = {
  id: string;
  title: string;
  group: string;
  created: number;
  updated: number;
  running?: boolean;
};

const KEY = "c4e.sessions.v1";
const ACTIVE = "c4e.active.v1";

function load(): SessionMeta[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = localStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as SessionMeta[]) : [];
  } catch {
    return [];
  }
}

function persist(list: SessionMeta[]) {
  localStorage.setItem(KEY, JSON.stringify(list));
}

function timeLabel(ts: number): string {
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
  const [activeId, setActiveId] = useState<string>("");

  useEffect(() => {
    const list = load();
    setSessions(list);
    const saved = localStorage.getItem(ACTIVE);
    if (saved && list.some((s) => s.id === saved)) setActiveId(saved);
    else if (list.length) setActiveId(list[0].id);
  }, []);

  const create = useCallback((firstMessage?: string): string => {
    const id = crypto.randomUUID();
    const meta: SessionMeta = {
      id,
      title: firstMessage ? firstMessage.slice(0, 24) : "新会话",
      group: "默认分组",
      created: Date.now(),
      updated: Date.now(),
    };
    setSessions((prev) => {
      const next = [meta, ...prev];
      persist(next);
      return next;
    });
    setActiveId(id);
    localStorage.setItem(ACTIVE, id);
    return id;
  }, []);

  const ensure = useCallback((id: string, title?: string) => {
    setSessions((prev) => {
      if (prev.some((s) => s.id === id)) return prev;
      const meta: SessionMeta = {
        id,
        title: title || "新会话",
        group: "默认分组",
        created: Date.now(),
        updated: Date.now(),
      };
      const next = [meta, ...prev];
      persist(next);
      return next;
    });
  }, []);

  const activate = useCallback((id: string) => {
    setActiveId(id);
    localStorage.setItem(ACTIVE, id);
  }, []);

  const rename = useCallback((id: string, title: string) => {
    setSessions((prev) => {
      const next = prev.map((s) => (s.id === id ? { ...s, title, updated: Date.now() } : s));
      persist(next);
      return next;
    });
  }, []);

  const remove = useCallback((id: string) => {
    setSessions((prev) => {
      const next = prev.filter((s) => s.id !== id);
      persist(next);
      return next;
    });
    setActiveId((cur) => {
      const nextActive = cur === id ? "" : cur;
      localStorage.setItem(ACTIVE, nextActive);
      return nextActive;
    });
  }, []);

  const touch = useCallback((id: string, title?: string) => {
    setSessions((prev) => {
      const next = prev.map((s) =>
        s.id === id ? { ...s, title: title || s.title, updated: Date.now() } : s
      );
      persist(next);
      return next;
    });
  }, []);

  return { sessions, activeId, create, ensure, activate, rename, remove, touch, timeLabel };
}
