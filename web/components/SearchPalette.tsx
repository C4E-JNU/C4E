"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { API_URL } from "./api";
import { Icon, type IconName } from "./icons";
import type { SearchHit, SearchResult, WebSearchResult, WebSource } from "./api";
import type { GroupMeta, SessionMeta } from "./useSessions";

type Props = {
  open: boolean;
  sessions: SessionMeta[];
  groups?: GroupMeta[];
  timeLabel: (ts: number) => string;
  activeGroupId?: string | null;
  onClose: () => void;
  onPick: (id: string) => void;
  onOpenFile?: (path: string, root: string) => void;
  onNew: () => void;
};

type Tab = "all" | "sessions" | "messages" | "files" | "web";
type Row =
  | { kind: "hit"; hit: SearchHit }
  | { kind: "web"; src: WebSource }
  | { kind: "session"; s: SessionMeta };

const TABS: { id: Tab; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "sessions", label: "任务" },
  { id: "messages", label: "消息" },
  { id: "files", label: "文件" },
  { id: "web", label: "网页" },
];

const KIND_ICON: Record<string, IconName> = {
  session: "layers",
  message: "file",
  file: "diff",
  group: "folder",
};

/**
 * 全局搜索面板（Ctrl+K）。
 *
 * 与 ZCode 的命令面板同一形态：一个输入框、按类型分组、上下键选、回车打开。
 * 区别在于数据来自服务端：消息正文在事件日志里、文件在分组目录里，
 * 前端只能过滤标题——那种搜索没有用。
 *
 * 「网页」页显示来源（标题 + 域名 + 摘要），这是用户核对答案的唯一途径；
 * 没有来源的搜索结果，本质上就是一段无法验证的生成文本。
 */
export default function SearchPalette({
  open,
  sessions,
  groups = [],
  timeLabel,
  activeGroupId,
  onClose,
  onPick,
  onOpenFile,
  onNew,
}: Props) {
  const [q, setQ] = useState("");
  const [tab, setTab] = useState<Tab>("all");
  const [idx, setIdx] = useState(0);
  const [data, setData] = useState<SearchResult | null>(null);
  const [web, setWeb] = useState<WebSearchResult | null>(null);
  const [webError, setWebError] = useState("");
  const [loading, setLoading] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setQ("");
      setIdx(0);
      setTab("all");
      setData(null);
      setWeb(null);
      setWebError("");
      window.setTimeout(() => inputRef.current?.focus(), 30);
    }
  }, [open]);

  const nameOf = (id?: string | null) => groups.find((g) => g.id === id)?.name || "未分组";

  // 空查询时显示最近任务：搜索面板打开就能当"任务切换器"用
  const recent = useMemo(
    () => [...sessions].sort((a, b) => b.updated - a.updated).slice(0, 8),
    [sessions],
  );

  // 关键词 → 服务端搜索（防抖 220ms）。网页走独立接口，失败不影响本地结果。
  useEffect(() => {
    const key = q.trim();
    if (!open || key.length === 0) {
      setData(null);
      setWeb(null);
      setWebError("");
      return;
    }
    let alive = true;
    setLoading(true);
    const timer = window.setTimeout(async () => {
      try {
        const scopes =
          tab === "sessions" ? "sessions"
          : tab === "messages" ? "messages"
          : tab === "files" ? "files"
          : "sessions,messages,files,groups";
        if (tab !== "web") {
          const d: SearchResult = await fetch(
            API_URL.search(key, scopes, activeGroupId || undefined),
            { cache: "no-store" },
          ).then((r) => r.json());
          if (alive) setData(d);
        }
        if (tab === "web" || tab === "all") {
          try {
            const w = await fetch(API_URL.webSearch(key, 6), { cache: "no-store" });
            const body = await w.json();
            if (!alive) return;
            if (!w.ok) {
              setWebError(body?.detail?.message || "网页搜索不可用");
              setWeb(null);
            } else {
              setWeb(body as WebSearchResult);
              setWebError("");
            }
          } catch {
            if (alive) setWebError("网页搜索请求失败");
          }
        }
      } finally {
        if (alive) setLoading(false);
      }
    }, 220);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [q, tab, open, activeGroupId]);

  const rows: Row[] = useMemo(() => {
    const key = q.trim();
    if (!key) return recent.map((s) => ({ kind: "session", s }));
    const out: Row[] = [];
    for (const g of data?.groups ?? []) {
      for (const hit of g.items) out.push({ kind: "hit", hit });
    }
    if (tab === "web" || tab === "all") {
      for (const src of web?.sources ?? []) out.push({ kind: "web", src });
    }
    return out;
  }, [q, data, web, tab, recent]);

  useEffect(() => { setIdx(0); }, [q, tab, rows.length]);

  const activate = useCallback(
    (row: Row | undefined) => {
      if (!row) return;
      if (row.kind === "session") {
        onPick(row.s.id);
        onClose();
      } else if (row.kind === "web") {
        window.open(row.src.url, "_blank", "noopener,noreferrer");
      } else {
        const h = row.hit;
        if (h.kind === "file" && h.path && h.root) {
          onOpenFile?.(h.path, h.root);
          onClose();
        } else if (h.sessionId || (h.kind === "session" && h.id)) {
          onPick((h.sessionId || h.id) as string);
          onClose();
        }
      }
    },
    [onPick, onClose, onOpenFile],
  );

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); onClose(); }
      if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(i + 1, rows.length - 1)); }
      if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(i - 1, 0)); }
      if (e.key === "Enter") {
        e.preventDefault();
        if (rows[idx]) activate(rows[idx]);
        else if (!q.trim()) onNew();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, rows, idx, activate, onNew, onClose, q]);

  if (!open) return null;

  const searched = data?.sources?.filter((s) => s.count > 0) ?? [];
  const webCount = web?.sources.length ?? 0;

  return (
    <div className="palette-mask" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="palette wide" role="dialog" aria-label="全局搜索">
        <div className="palette-input">
          <span>⌕</span>
          <input
            ref={inputRef}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="搜索任务、消息、文件；也可直接搜网页"
          />
          {loading && <span className="palette-load">搜索中</span>}
          <span className="palette-esc">ESC</span>
        </div>

        <div className="palette-tabs">
          {TABS.map((t) => (
            <button
              key={t.id}
              className={`palette-tab${tab === t.id ? " on" : ""}`}
              onClick={() => setTab(t.id)}
            >
              {t.label}
            </button>
          ))}
          <span className="palette-src">
            {q.trim()
              ? `来源：${[
                  "任务标题",
                  "对话消息",
                  "分组文件",
                  "分组",
                  ...(webCount ? ["网页"] : []),
                ].join(" · ")}`
              : "最近任务"}
          </span>
        </div>

        <div className="palette-list">
          {q.trim() && rows.length === 0 && !loading && (
            <div className="empty-hint">
              {webError ? `网页搜索：${webError}` : "没有匹配结果。试试更短的关键词。"}
            </div>
          )}
          {!q.trim() && rows.length === 0 && <div className="empty-hint">还没有任务</div>}

          {rows.map((row, i) => {
            if (row.kind === "session") {
              return (
                <button
                  key={row.s.id}
                  className={`palette-item${i === idx ? " on" : ""}`}
                  onMouseEnter={() => setIdx(i)}
                  onClick={() => activate(row)}
                >
                  <span className="pi-kind"><Icon name={KIND_ICON.session} size={13} /></span>
                  <span className="pi-title">
                    <small className="pi-group">{nameOf(row.s.groupId)}</small>
                    {row.s.title}
                  </span>
                  <span className="pi-time">{timeLabel(row.s.updated)}</span>
                </button>
              );
            }
            if (row.kind === "web") {
              return (
                <button
                  key={row.src.url + i}
                  className={`palette-item web${i === idx ? " on" : ""}`}
                  onMouseEnter={() => setIdx(i)}
                  onClick={() => activate(row)}
                >
                  <span className="pi-kind web"><Icon name="globe" size={13} /></span>
                  <span className="pi-title">
                    <small className="pi-group">
                      网页来源 · {hostOf(row.src.url)}
                    </small>
                    {row.src.title}
                    {row.src.snippet && <em className="pi-snippet">{row.src.snippet}</em>}
                  </span>
                  <span className="pi-time">打开</span>
                </button>
              );
            }
            return <HitRow key={`${row.hit.kind}-${row.hit.id || row.hit.sessionId}-${row.hit.path || row.hit.line || i}`} hit={row.hit} active={i === idx} onHover={() => setIdx(i)} onClick={() => activate(row)} timeLabel={timeLabel} q={q} />;
          })}
        </div>

        <div className="palette-foot">
          <span>↑↓ 选择 · ↵ 打开 · ESC 关闭</span>
          {searched.length > 0 && (
            <span className="pf-stat">
              {searched.map((s) => `${s.label} ${s.count}`).join(" · ")}
            </span>
          )}
          <button className="pi-new" onClick={onNew}>＋ 新建任务</button>
        </div>
      </div>
    </div>
  );
}

function HitRow({
  hit, active, onHover, onClick, timeLabel, q,
}: {
  hit: SearchHit;
  active: boolean;
  onHover: () => void;
  onClick: () => void;
  timeLabel: (ts: number) => string;
  q: string;
}) {
  const icon = KIND_ICON[hit.kind] || "dot";
  const sub =
    hit.kind === "file"
      ? `${hit.group} · ${hit.path}${hit.line ? `:${hit.line}` : ""}`
      : hit.kind === "message"
        ? `${hit.group} · ${hit.role || ""} · ${hit.title || ""}`
        : hit.kind === "group"
          ? hit.path
          : hit.group;
  return (
    <button className={`palette-item${active ? " on" : ""}`} onMouseEnter={onHover} onClick={onClick}>
      <span className="pi-kind"><Icon name={icon} size={13} /></span>
      <span className="pi-title">
        <small className="pi-group">{sub}</small>
        {hit.kind === "session" || hit.kind === "group" ? (
          <b>{hit.title}</b>
        ) : (
          <Highlight text={hit.snippet || hit.title || ""} q={q} />
        )}
      </span>
      <span className="pi-time">
        {hit.path ? "打开文件" : hit.at ? timeLabel(hit.at) : hit.count ? `${hit.count} 个任务` : ""}
      </span>
    </button>
  );
}

/** 命中词高亮：搜索面板里"为什么这条出现在结果里"要一眼可见 */
function Highlight({ text, q }: { text: string; q: string }) {
  const key = q.trim();
  if (!key) return <>{text}</>;
  const idx = text.toLowerCase().indexOf(key.toLowerCase());
  if (idx < 0) return <>{text}</>;
  return (
    <>
      {text.slice(0, idx)}
      <mark>{text.slice(idx, idx + key.length)}</mark>
      {text.slice(idx + key.length)}
    </>
  );
}

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}
