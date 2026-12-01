"use client";

/**
 * 右侧对话历史标尺（WorkBuddy 同款）。
 *
 * 主流对照：WorkBuddy / ZCode 的长对话都会在右缘挂一条"轮次标尺"——
 * 收起时是一列短横线，悬停展开成可点击的历史条目，点哪条滚到哪条。
 * 这么做的原因不是好看：长对话里翻回上文只能靠滚轮找，成本极高。
 *
 * 2026-12-01 修位置（用户反馈"右侧拖动框位置不对"）：
 * 之前整条标尺是 `justify-content:center`，几个短横线垂直居中悬在正文中间——
 * 既压字，位置也不代表任何东西（两轮对话的标尺和第 40 轮的标尺长得一模一样）。
 * 现在按**每条消息在全文里的相对位置**摆放（顶部 ≈ 0%，底部 ≈ 100%），
 * 标尺本身就是一张缩略图：横线在哪，这一轮就在哪；滚到底时最底下那条亮。
 *
 * 实现取的是"事件日志投影"的现成数据（useChat 的 messages），不额外请求：
 * 每条 user 消息就是一个锚点，锚点 id 打在消息 DOM 的 data-mid 上。
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { UIMessage } from "ai";
import { Icon } from "./icons";

type Props = {
  messages: UIMessage[];
  /** 对话滚动容器：既用来读 scrollTop，也用来找锚点 */
  viewportRef: React.RefObject<HTMLDivElement | null>;
  /** 用户手动跳转时要关掉"自动贴底"，交回给 ChatView 处理 */
  onJump?: () => void;
};

function textOf(m: UIMessage): string {
  const t = m.parts
    .filter((p) => p.type === "text")
    .map((p) => (p as { text: string }).text)
    .join(" ")
    .replace(/\s+/g, " ")
    .trim();
  return t || "（空消息）";
}

export default function ChatOutline({ messages, viewportRef, onJump }: Props) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  /** 每条消息在全文中的相对位置（0–100，%）：标尺上横线的 top */
  const [tops, setTops] = useState<number[]>([]);
  const raf = useRef(0);

  const items = useMemo(
    () =>
      messages
        .filter((m) => m.role === "user")
        .map((m) => ({ id: m.id, text: textOf(m) })),
    [messages],
  );

  /**
   * 量一遍所有锚点的相对位置。
   *
   * 用 "rect 差值 + scrollTop" 而不是 offsetTop：消息的 offsetParent 不一定是
   * 滚动容器，在 flex 布局里 offsetTop 会以 .conv-pane 为基准，滚到一半就全错位。
   * 百分比而不是像素：标尺自身高度跟窗口走，按比例摆才对齐。
   */
  const measure = useCallback(() => {
    const el = viewportRef.current;
    if (!el) return;
    const total = Math.max(1, el.scrollHeight);
    const contentTop = el.getBoundingClientRect().top - el.scrollTop;
    const next = items.map((it) => {
      const node = el.querySelector<HTMLElement>(`[data-mid="${it.id}"]`);
      if (!node) return 0;
      const offset = node.getBoundingClientRect().top - contentTop;
      // 夹到 1–99：贴边的横线会被圆角容器切掉一半，看着像少了一条
      return Math.min(99, Math.max(1, (offset / total) * 100));
    });
    setTops(next);
  }, [items, viewportRef]);

  // 位置会随流式输出、窗口缩放变化，滚动不一定触发；统一走 rAF 合并，
  // 避免一帧里量十几次（每条消息一次 querySelector，长对话下很贵）
  useEffect(() => {
    const el = viewportRef.current;
    if (!el || items.length === 0) return;
    const schedule = () => {
      if (raf.current) return;
      raf.current = requestAnimationFrame(() => {
        raf.current = 0;
        measure();
      });
    };
    measure();
    el.addEventListener("scroll", schedule, { passive: true });
    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(schedule);
      ro.observe(el);
      const inner = el.firstElementChild;
      if (inner) ro.observe(inner);
    }
    return () => {
      el.removeEventListener("scroll", schedule);
      ro?.disconnect();
      if (raf.current) cancelAnimationFrame(raf.current);
      raf.current = 0;
    };
  }, [items, measure, viewportRef]);

  // 当前读到哪一轮：以"视口顶部往下 72px"为基准，最后一个越线的锚点就是当前
  useEffect(() => {
    const el = viewportRef.current;
    if (!el || items.length === 0) return;
    const onScroll = () => {
      const base = el.getBoundingClientRect().top;
      let idx = 0;
      items.forEach((it, i) => {
        const node = el.querySelector<HTMLElement>(`[data-mid="${it.id}"]`);
        if (node && node.getBoundingClientRect().top - base <= 72) idx = i;
      });
      setActive(idx);
    };
    onScroll();
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, [items, viewportRef]);

  const jump = useCallback(
    (id: string) => {
      const el = viewportRef.current;
      const node = el?.querySelector<HTMLElement>(`[data-mid="${id}"]`);
      if (!el || !node) return;
      // 直接改 scrollTop 而不是 scrollIntoView：后者会连带滚动整个页面，
      // 在"内容区自己滚动"的布局里会把顶栏也推走。
      const delta = node.getBoundingClientRect().top - el.getBoundingClientRect().top;
      el.scrollTo({ top: Math.max(0, el.scrollTop + delta - 12), behavior: "smooth" });
      onJump?.();
    },
    [onJump, viewportRef],
  );

  const toBottom = useCallback(() => {
    const el = viewportRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    onJump?.();
  }, [onJump, viewportRef]);

  // 只有一轮时标尺没有导航价值，一列孤零零的短横线反而像渲染残渣（用户反馈过）。
  // 两轮以上才挂出来。
  if (items.length < 2) return null;

  return (
    <div
      className={`chat-outline${open ? " open" : ""}`}
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      {open && (
        <div className="co-panel" role="list" aria-label="对话历史">
          {items.map((it, i) => (
            <button
              key={it.id}
              type="button"
              role="listitem"
              className={`co-row${i === active ? " on" : ""}`}
              onClick={() => jump(it.id)}
              title={it.text}
            >
              <span className="co-idx">{i + 1}</span>
              <span className="co-txt">{it.text}</span>
              <span className="co-dash" aria-hidden />
            </button>
          ))}
          <button type="button" className="co-bottom" onClick={toBottom} title="回到最新">
            <Icon name="arrowDown" size={12} />
            回到最新
          </button>
        </div>
      )}

      <div className="co-rail">
        {items.map((it, i) => (
          <button
            key={it.id}
            type="button"
            className={`co-tick${i === active ? " on" : ""}`}
            onClick={() => jump(it.id)}
            title={it.text}
            aria-label={`跳到第 ${i + 1} 轮`}
            style={{
              top: `${tops[i] ?? 0}%`,
              width: Math.min(20, 10 + Math.round(it.text.length / 16)),
            }}
          />
        ))}
      </div>
    </div>
  );
}
