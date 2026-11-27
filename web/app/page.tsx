"use client";

import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport, type UIMessage } from "ai";
import { useState, useEffect } from "react";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/chat";

type ToolPart = {
  type: string;
  toolCallId?: string;
  input?: unknown;
  output?: unknown;
  state?: string;
};

function isToolPart(part: unknown): part is ToolPart {
  return typeof part === "object" && part !== null && (part as { type?: string }).type?.startsWith("tool-") === true;
}

function ToolCard({ part }: { part: ToolPart }) {
  const name = part.type.replace(/^tool-/, "");
  const done = part.state === "output-available" || part.output !== undefined;
  return (
    <div className={`tool-card${done ? " done" : ""}`}>
      <div className="tool-name">{done ? "✓" : "↻"} {name}</div>
      {part.input !== undefined && (
        <pre>参数：{JSON.stringify(part.input)}</pre>
      )}
      {part.output !== undefined && (
        <pre>结果：{typeof part.output === "string" ? part.output : JSON.stringify(part.output)}</pre>
      )}
    </div>
  );
}

export default function Page() {
  const [sessionId, setSessionId] = useState<string>("");
  const [input, setInput] = useState("");

  useEffect(() => {
    setSessionId(crypto.randomUUID());
  }, []);

  const { messages, sendMessage, status, stop } = useChat({
    transport: new DefaultChatTransport({ api: API }),
    id: sessionId || undefined,
  });

  const busy = status === "submitted" || status === "streaming";

  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!input.trim() || busy) return;
    sendMessage({ text: input });
    setInput("");
  }

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          fastWork v2
          <small>生产级 Agent 全栈</small>
        </div>
        <button className="new-btn" onClick={() => setSessionId(crypto.randomUUID())}>
          + 新会话
        </button>
        <div className="status">
          <div><span className="dot" />后端 <b>{API.includes("localhost") ? "localhost:8000" : "已连接"}</b></div>
          <div style={{ marginTop: 6 }}>会话 <b>{sessionId.slice(0, 8) || "初始化中"}</b></div>
          <div style={{ marginTop: 6 }}>状态 <b>{status}</b></div>
        </div>
      </aside>

      <main className="main">
        <div className="topbar">
          <h1>智能体工作台</h1>
          <span className="badge">LangGraph · FastAPI · AI SDK</span>
        </div>

        <div className="messages">
          {messages.length === 0 && (
            <div style={{ margin: "auto", textAlign: "center", color: "var(--muted)" }}>
              <p style={{ fontSize: 18, color: "var(--text)" }}>fastWork v2</p>
              <p>试试：算一下 123 乘以 456？</p>
              <p>或：列出当前工作区有哪些文件</p>
            </div>
          )}
          {messages.map((m: UIMessage) => (
            <div key={m.id} className={`msg ${m.role}`}>
              <div className="role">{m.role === "user" ? "你" : "助手"}</div>
              {m.parts.map((part, i) => {
                if (part.type === "text") {
                  return <div key={i} className="text">{part.text}</div>;
                }
                if (isToolPart(part)) {
                  return <ToolCard key={i} part={part} />;
                }
                return null;
              })}
            </div>
          ))}
          {status === "submitted" && <div className="role" style={{ margin: "0 auto" }}>思考中…</div>}
        </div>

        <div className="composer">
          <form className="form" onSubmit={submit}>
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={busy}
              placeholder="输入消息，回车发送…"
            />
            {busy ? (
              <button type="button" onClick={() => stop()}>停止</button>
            ) : (
              <button type="submit">发送</button>
            )}
          </form>
          <div className="hint">工具轨迹实时显示 · 支持多轮对话 · SSE 流式输出</div>
        </div>
      </main>
    </div>
  );
}
