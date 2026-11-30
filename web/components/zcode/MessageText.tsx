"use client";

/**
 * 消息正文渲染。
 *
 * 引擎：streamdown 2.8（ZCode packages/ui/src/components/ai-elements/message.tsx 用的同一个）
 * 排版：标题层级 / 链接样式 / 插件组合全部照 ZCode 原文
 *       （见 message.tsx 的 messageMarkdownHeadingClassNames、messageLinkClassName、streamdownPlugins）
 *
 * 与 ZCode 的差异只有一处：文件链接不做"在桌面编辑器打开"，改为回调打开本项目悬浮窗。
 * 桌面端 file-menu / IPC 那一套在 Web 环境不存在，属于必要替换。
 */

import { memo, useMemo, type ComponentProps } from "react";
import { cjk } from "@streamdown/cjk";
import { code } from "@streamdown/code";
import { createMathPlugin } from "@streamdown/math";
import { mermaid } from "@streamdown/mermaid";
import { Streamdown } from "streamdown";

const mathPlugin = createMathPlugin({ singleDollarTextMath: true });
const plugins = { cjk, code, math: mathPlugin, mermaid };

// 逐字取自 ZCode message.tsx
const HEADING: Record<string, string> = {
  h1: "mt-6 mb-4 text-ui-xl font-semibold",
  h2: "mt-6 mb-4 text-ui-lg font-semibold",
  h3: "mt-6 mb-4 text-ui-base font-semibold",
  h4: "mt-6 mb-4 text-ui-base font-semibold",
  h5: "mt-6 mb-4 text-ui-base font-medium",
  h6: "mt-6 mb-4 text-ui-base font-normal",
};

const LINK_CLASS =
  "wrap-anywhere text-ui-base font-medium text-icon-blue no-underline decoration-dotted underline-offset-4 hover:underline";

type Props = {
  text: string;
  streaming?: boolean;
  theme?: "light" | "dark";
  onOpenFile?: (path: string) => void;
  /** user：出现在气泡里，行距收紧、不抢气泡本身的排版 */
  variant?: "assistant" | "user";
};

function MessageTextInner({ text, streaming, theme = "light", onOpenFile, variant = "assistant" }: Props) {
  const components = useMemo(
    () => ({
      a: ({ children, href, className }: ComponentProps<"a">) => {
        const target = typeof href === "string" ? href : "";
        // 非链接（无扩展名）的相对路径也当文件打开：模型引用的文件类型不可枚举，
        // 白名单会让 .docx/.xlsx/.png 这类引用变成不可点的纯文本（2026-12-01 修复）。
        // 打开失败时 FileModal 会明确报错，不会静默。
        const isFile = Boolean(target) && !/^https?:/i.test(target) && !/^[?#]/.test(target);
        if (isFile && onOpenFile) {
          return (
            <button
              type="button"
              className={`${LINK_CLASS} ${className ?? ""}`}
              onClick={() => onOpenFile(target.replace(/^\.\//, ""))}
            >
              {children}
            </button>
          );
        }
        if (/^https?:/i.test(target)) {
          return (
            <a href={target} target="_blank" rel="noreferrer noopener" className={`${LINK_CLASS} ${className ?? ""}`}>
              {children}
            </a>
          );
        }
        return <span className={className}>{children}</span>;
      },
      h1: ({ children }: ComponentProps<"h1">) => <h1 className={HEADING.h1}>{children}</h1>,
      h2: ({ children }: ComponentProps<"h2">) => <h2 className={HEADING.h2}>{children}</h2>,
      h3: ({ children }: ComponentProps<"h3">) => <h3 className={HEADING.h3}>{children}</h3>,
      h4: ({ children }: ComponentProps<"h4">) => <h4 className={HEADING.h4}>{children}</h4>,
      h5: ({ children }: ComponentProps<"h5">) => <h5 className={HEADING.h5}>{children}</h5>,
      h6: ({ children }: ComponentProps<"h6">) => <h6 className={HEADING.h6}>{children}</h6>,
    }),
    [onOpenFile],
  );

  return (
    <Streamdown
      className={
        variant === "user"
          ? "msg-md msg-md-user space-y-2 text-ui-base leading-relaxed"
          : "msg-md space-y-4 text-ui-base leading-relaxed"
      }
      mode={streaming ? "streaming" : "static"}
      parseIncompleteMarkdown={streaming}
      plugins={plugins}
      components={components}
      shikiTheme={theme === "dark" ? ["github-dark", "github-dark"] : ["github-light", "github-light"]}
      animated={false}
      isAnimating={false}
      linkSafety={{ enabled: false }}
    >
      {text}
    </Streamdown>
  );
}

export const MessageText = memo(MessageTextInner);
