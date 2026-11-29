"use client";

import type { UIMessage } from "ai";
import ToolTrace from "./ToolTrace";
import type { ToolPart } from "./types";

export function isToolPart(part: unknown): part is ToolPart {
  return (
    typeof part === "object" &&
    part !== null &&
    (part as { type?: string }).type?.startsWith("tool-") === true
  );
}

type Props = { messages: UIMessage[]; busy: boolean; sessionTitle: string };

export default function ChatStream({ messages, busy, sessionTitle }: Props) {
  void sessionTitle;
  return (
    <div className="messages">
      {messages.length === 0 && (
        <div style={{ margin: "auto", textAlign: "center", color: "var(--text-muted)" }}>
          <img src="/c4e-logo.png" alt="" style={{ height: 90, objectFit: "contain" }} />
          <p style={{ fontSize: 15, color: "var(--text)", marginTop: 16 }}>今天帮你做些什么？</p>
          <p>试试：算一下 123 乘以 456？</p>
          <p>或：列出当前工作区有哪些文件</p>
        </div>
      )}
      {messages.map((m) => {
        if (m.role === "user") {
          return (
            <div key={m.id} className="msg user">
              {m.parts.map((part, i) =>
                part.type === "text" ? <div key={i} className="msg-text">{part.text}</div> : null
              )}
            </div>
          );
        }
        return (
          <div key={m.id} className="msg assistant">
            <div className="msg-avatar"><img src="/c4e-icon.png" alt="" /></div>
            <div className="msg-body">
              <div className="msg-meta">
                <b>C4E Agent</b>
                <span className="fold-tag">已完成 ✓</span>
              </div>
              <details className="fold-tag" style={{ display: "block", marginBottom: 8 }}>
                <summary>深度思考</summary>
                <div style={{ padding: "4px 0", color: "var(--text-secondary)" }}>
                  工具调用与中间结果见下方卡片（已按你的要求全量展开）。
                </div>
              </details>
              {m.parts.map((part, i) => {
                if (part.type === "text") {
                  return <div key={i} className="msg-text">{part.text}</div>;
                }
                if (isToolPart(part)) {
                  return <ToolTrace key={i} part={part} />;
                }
                return null;
              })}
            </div>
          </div>
        );
      })}
      {busy && <div className="thinking">思考中…</div>}
    </div>
  );
}
