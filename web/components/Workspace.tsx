"use client";

import { useChatRuntime } from "@assistant-ui/react-ai-sdk";
import { DefaultChatTransport } from "ai";
import { useState } from "react";
import { API_URL } from "./api";
import Sidebar from "./Sidebar";
import AuiThread from "./AuiThread";
import TracePanel from "./TracePanel";
import FileModal from "./FileModal";

type Props = {
  sessionId: string;
  onSessionChange: (id: string) => void;
  onBack: () => void;
};

export default function Workspace({ sessionId, onSessionChange, onBack }: Props) {
  const [openFile, setOpenFile] = useState<string | null>(null);

  const runtime = useChatRuntime({
    transport: new DefaultChatTransport({ api: API_URL.chat }),
  });

  return (
    <div className="workspace">
      <div className="windowbar">
        <div className="win-dots"><i /><i /><i /></div>
        <div className="wb-menus"><span>编辑(E)</span><span>窗口(W)</span><span>帮助(H)</span></div>
        <span className="wb-right">C4E Agent · assistant-ui 基座 + affectui 过程组件</span>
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
            <h1>新会话</h1>
            <div className="head-actions">
              <button className="icon-btn" title="搜索">⌕</button>
              <button className="icon-btn" title="分享">↗</button>
              <button className="icon-btn" title="更多">⋯</button>
            </div>
          </div>

          <AuiThread runtime={runtime} />
        </main>

        <TracePanel onOpenFile={setOpenFile} />
        <FileModal path={openFile} onClose={() => setOpenFile(null)} />
      </div>
    </div>
  );
}
