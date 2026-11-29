"use client";

import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport } from "ai";
import { useState, type FormEvent } from "react";
import { API_URL } from "./api";
import Sidebar from "./Sidebar";
import ChatStream, { isToolPart } from "./ChatStream";
import TracePanel from "./TracePanel";
import FileModal from "./FileModal";
import type { ToolPart } from "./types";

type Props = {
  sessionId: string;
  onSessionChange: (id: string) => void;
  onBack: () => void;
};

export default function Workspace({ sessionId, onSessionChange, onBack }: Props) {
  const [input, setInput] = useState("");
  const [openFile, setOpenFile] = useState<string | null>(null);
  const [traceOpen, setTraceOpen] = useState(true);

  const { messages, sendMessage, status, stop } = useChat({
    transport: new DefaultChatTransport({ api: API_URL.chat }),
    id: sessionId || undefined,
  });

  const busy = status === "submitted" || status === "streaming";
  // 每次 render 从最新 messages 重算，工具卡片的 input/output 随流实时更新
  const traces: ToolPart[] = messages.flatMap((m) =>
    m.parts.filter(isToolPart).map((p) => p as ToolPart)
  );

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!input.trim() || busy) return;
    sendMessage({ text: input });
    setInput("");
  }

  return (
    <div className="workspace">
      <Sidebar
        sessionId={sessionId}
        onSessionChange={onSessionChange}
        onNewSession={() => onSessionChange(crypto.randomUUID())}
        onBack={onBack}
        onOpenFile={setOpenFile}
      />

      <main className="main">
        <div className="topbar">
          <div>
            <h1>智能体工作台</h1>
            <span className="topbar-sub">会话 {sessionId.slice(0, 8) || "初始化中"}</span>
          </div>
          <div className="topbar-actions">
            <span className="badge">C4E · LangGraph</span>
            <span className="badge">{status}</span>
          </div>
        </div>

        <ChatStream messages={messages} busy={busy} />

        <div className="composer">
          <form className="form" onSubmit={submit}>
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={busy}
              placeholder="输入消息，回车发送…"
            />
            {busy ? (
              <button type="button" onClick={stop}>停止</button>
            ) : (
              <button type="submit">发送</button>
            )}
          </form>
          <div className="hint">工具参数与返回全量展示 · 会话自动持久化 · SSE 流式输出</div>
        </div>
      </main>

      <TracePanel traces={traces} open={traceOpen} onToggle={() => setTraceOpen((v) => !v)} />
      <FileModal path={openFile} onClose={() => setOpenFile(null)} />
    </div>
  );
}
