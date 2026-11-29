"use client";

/**
 * ZCode 组件的本地适配层。
 *
 * 来源：D:\面试与项目\ZCode前端参考\ZCode-src\packages\ui\src\
 * 原组件（reasoning / message / code-block）依赖 ZCode 内部的 store、i18n、
 * 文件菜单、预览上下文。这些在本项目不存在，这里用最小实现补齐，
 * 让原组件代码本身保持逐字不变（只改 import 指向）。
 *
 * 对应关系：
 *   @/i18n/IntlProvider            → useZCodeIntl
 *   @/ToolCallBlocks/QueuedSummaryContent → QueuedSummaryContent
 *   @/mentions/components/scrollMask      → useBottomFollowingScroll
 *   @/v4/conversationRowContext            → SummaryPreviewContext
 *   @zcode/shared/test-ids                 → TID_*
 */

import {
  createContext,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  type CSSProperties,
  type ReactNode,
} from "react";

/* ---------------- 测试 id ---------------- */
export const TID_CHAT_REASONING_TRIGGER = "chat-reasoning-trigger";
export const TID_CHAT_REASONING_CONTENT = "chat-reasoning-content";

/* ---------------- 分组预览上下文（我们不启用，恒 false） ---------------- */
export const SummaryPreviewContext = createContext<boolean>(false);

/* ---------------- 文案 ---------------- */
const ZH_MESSAGES: Record<string, string> = {
  "chat.reasoning.thinking": "正在思考",
  "chat.reasoning.thought": "思考过程",
  "chat.reasoning.durationFewSeconds": "几秒",
  "chat.reasoning.durationSeconds": "用时 {seconds} 秒",
  "chat.message.copy": "复制",
  "chat.message.copied": "已复制",
  "chat.message.retry": "重试",
  "chat.message.openInEditor": "在编辑器中打开",
  "chat.message.revealInFolder": "在文件夹中显示",
};

type IntlShape = {
  formatMessage: (
    descriptor: { id: string },
    values?: Record<string, string | number>,
  ) => string;
};

export function useZCodeIntl(): { intl: IntlShape } {
  const intl = useMemo<IntlShape>(
    () => ({
      formatMessage: (descriptor, values) => {
        let text = ZH_MESSAGES[descriptor.id] ?? descriptor.id;
        if (values) {
          for (const [key, value] of Object.entries(values)) {
            text = text.replace(`{${key}}`, String(value));
          }
        }
        return text;
      },
    }),
    [],
  );
  return { intl };
}

/* ---------------- 队列摘要：直接渲染当前文本 ---------------- */
export function QueuedSummaryContent({
  primaryText,
}: {
  contentKey?: string;
  contentRefreshVersion?: string;
  primaryText: ReactNode;
  enabled?: boolean;
}): ReactNode {
  return primaryText;
}

/* ---------------- 跟随底部滚动 ---------------- */
export function useBottomFollowingScroll(active: boolean, content: unknown): {
  scrollRef: React.RefObject<HTMLDivElement | null>;
  contentRef: React.RefObject<HTMLDivElement | null>;
  onScroll: () => void;
  maskData: string;
  maskStyle: CSSProperties | undefined;
} {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const contentRef = useRef<HTMLDivElement | null>(null);
  const pinnedRef = useRef(true);

  const onScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    pinnedRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
  }, []);

  useEffect(() => {
    if (!active) return;
    const el = scrollRef.current;
    if (el && pinnedRef.current) el.scrollTop = el.scrollHeight;
  }, [active, content]);

  return {
    scrollRef,
    contentRef,
    onScroll,
    maskData: "none",
    maskStyle: undefined,
  };
}

/* ---------------- 主题 ---------------- */
export type Theme = "light" | "dark";

export function useTheme(): Theme {
  if (typeof document === "undefined") return "light";
  return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

/* ---------------- 日志 ---------------- */
export const logger = {
  debug: (...args: unknown[]) => console.debug("[zcode]", ...args),
  info: (...args: unknown[]) => console.info("[zcode]", ...args),
  warn: (...args: unknown[]) => console.warn("[zcode]", ...args),
  error: (...args: unknown[]) => console.error("[zcode]", ...args),
};
