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

type Props = { messages: UIMessage[]; busy: boolean };

export default function ChatStream({ messages, busy }: Props) {
  return (
    <div className="messages">
      {messages.length === 0 && (
        <div className="messages-empty">
          <img src="/c4e-icon.png" alt="" />
          <p>试试：算一下 123 乘以 456？</p>
          <p>或：列出当前工作区有哪些文件</p>
        </div>
      )}
      {messages.map((m) => (
        <div key={m.id} className={`msg ${m.role}`}>
          <div className="msg-role">{m.role === "user" ? "你" : "助手"}</div>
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
      ))}
      {busy && <div className="thinking">思考中…</div>}
    </div>
  );
}
