"use client";

import { useEffect, useState } from "react";
import { useChatRuntime } from "@assistant-ui/react-ai-sdk";
import { DefaultChatTransport } from "ai";
import { API_URL } from "./api";
import Sidebar from "./Sidebar";
import AuiThread from "./AuiThread";
import TracePanel from "./TracePanel";
import FileModal from "./FileModal";
import SettingsModal, { loadSettings } from "./SettingsModal";
import { useSessions } from "./useSessions";

type Props = { onBack: () => void };

export default function Workspace({ onBack }: Props) {
  const [openFile, setOpenFile] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [toast, setToast] = useState("");
  const [ready, setReady] = useState(false);
  const [title, setTitle] = useState("新会话");

  const { sessions, activeId, create, ensure, activate, rename, remove, touch, timeLabel } = useSessions();

  // 主题和字号在挂载时应用
  useEffect(() => {
    const s = loadSettings();
    document.documentElement.setAttribute("data-theme", s.theme);
    document.documentElement.style.setProperty("--font-scale", String(s.fontScale));
    fetch(API_URL.status).then((r) => r.json()).then(() => setReady(true)).catch(() => setReady(false));
  }, []);

  // 初始会话：没有就建一个
  useEffect(() => {
    if (sessions.length === 0 && !activeId) create();
  }, [sessions.length, activeId, create]);

  useEffect(() => {
    const cur = sessions.find((s) => s.id === activeId);
    setTitle(cur?.title || "新会话");
  }, [sessions, activeId]);

  // 后端会话存在则登记（首条消息时后端会建），这里先确保本地有
  useEffect(() => {
    if (activeId) ensure(activeId);
  }, [activeId, ensure]);

  // id 必须随 activeId 变化：切换会话时组件用 key 重建 runtime，
  // 后端 checkpointer 用同一个 thread_id 恢复历史。
  const runtime = useChatRuntime({
    id: activeId || undefined,
    transport: new DefaultChatTransport({ api: API_URL.chat }),
  });

  function showToast(msg: string) {
    setToast(msg);
    window.setTimeout(() => setToast(""), 2200);
  }

  function newSession() { create(); showToast("已新建会话"); }
  function deleteSession(id: string) { remove(id); showToast("会话已删除"); }

  return (
    <div className="workspace">
      <div className="windowbar">
        <div className="win-dots"><i /><i /><i /></div>
        <div className="wb-menus"><span>编辑(E)</span><span>窗口(W)</span><span>帮助(H)</span></div>
        <span className="wb-right">
          <span>C4E Agent · assistant-ui 基座</span>
          <button className="icon-btn" onClick={() => setSettingsOpen(true)} title="设置">⚙</button>
        </span>
      </div>

      <div className="workspace-body">
        <Sidebar
          sessions={sessions} activeId={activeId} timeLabel={timeLabel}
          onActivate={activate} onNewSession={newSession}
          onRename={rename} onDelete={deleteSession}
          onBack={onBack} onOpenFile={setOpenFile}
          onOpenSettings={() => setSettingsOpen(true)} ready={ready}
        />

        <main className="main">
          <div className="chat-head">
            <h1>{title}</h1>
            <div className="head-actions">
              <button className="icon-btn" title="搜索" onClick={() => showToast("搜索会话内容（占位）")}>⌕</button>
              <button className="icon-btn" title="分享" onClick={() => showToast("分享功能（占位）")}>↗</button>
              <button className="icon-btn" title="更多" onClick={() => setSettingsOpen(true)}>⋯</button>
            </div>
          </div>
          <AuiThread key={activeId} runtime={runtime} title={title}
            onFirstMessage={(text) => { if (activeId) touch(activeId, text.slice(0, 24)); }} />
        </main>

        <TracePanel onOpenFile={setOpenFile} onToast={showToast} />
        <FileModal path={openFile} onClose={() => setOpenFile(null)} />
        <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} onToast={showToast} />
        {toast && <div className="toast">{toast}</div>}
      </div>
    </div>
  );
}
