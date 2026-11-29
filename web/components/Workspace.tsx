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

  const { messages, sendMessage, status, stop } = useChat({
    transport: new DefaultChatTransport({ api: API_URL.chat }),
    id: sessionId || undefined,
  });

  const busy = status === "submitted" || status === "streaming";
  const traces: ToolPart[] = messages.flatMap((m) =>
    m.parts.filter(isToolPart).map((p) => p as ToolPart)
  );
  const title = messages[0]?.parts.find((p) => p.type === "text")?.text?.slice(0, 40) || "新会话";

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!input.trim() || busy) return;
    sendMessage({ text: input });
    setInput("");
  }

  return (
    <div className="workspace">
      <div className="windowbar">
        <div className="win-dots"><i /><i /><i /></div>
        <div className="wb-menus"><span>编辑(E)</span><span>窗口(W)</span><span>帮助(H)</span></div>
        <span className="wb-right">C4E Agent · {traces.length} 个工具调用</span>
      </div>

      <div className="workspace-body">
        <Sidebar
          sessionId={sessionId}
          onSessionChange={onSessionChange}
          onNewSession={() => onSessionChange(crypto.randomUUID())}
          onBack={onBack}
          onOpenFile={setOpenFile}
        />

        <main className="main">
          <div className="chat-head">
            <h1>{title}</h1>
            <div className="head-actions">
              <button className="icon-btn" title="搜索">⌕</button>
              <button className="icon-btn" title="分享">↗</button>
              <button className="icon-btn" title="更多">⋯</button>
            </div>
          </div>

          <ChatStream messages={messages} busy={busy} sessionTitle={title} />

          <div className="composer">
            <form className="composer-box" onSubmit={submit}>
              <textarea
                className="composer-input"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    submit(e as unknown as FormEvent);
                  }
                }}
                placeholder="今天帮你做些什么？ @ 添加上下文、调用技能与指令"
                rows={1}
              />
              <div className="composer-bar">
                <button type="button" className="pill" title="添加">＋</button>
                <button type="button" className="pill">允许完全访问 ▾</button>
                <span className="spacer" />
                <span className="pill model">DeepSeek · deepseek-chat</span>
                <button type="button" className="icon-btn" title="语音">🎙</button>
                {busy ? (
                  <button type="button" className="send-btn" onClick={stop} title="停止">■</button>
                ) : (
                  <button type="submit" className="send-btn" title="发送">↑</button>
                )}
              </div>
            </form>
            <div className="composer-foot">内容由 C4E Agent 生成 · 请核实重要信息</div>
          </div>
        </main>

        <TracePanel onOpenFile={setOpenFile} />
        <FileModal path={openFile} onClose={() => setOpenFile(null)} />
      </div>
    </div>
  );
}
