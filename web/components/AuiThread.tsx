"use client";

import {
  AssistantRuntimeProvider,
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  useAuiState,
  type AssistantRuntime,
} from "@assistant-ui/react";
import { ToolCallCard } from "./affectui/ToolCallCard";
import { ThinkingLoader } from "./affectui/ThinkingLoader";
import type { ToolCallMessagePartProps } from "./aui-types";

function AuiToolCard({ toolName, args, result, status }: ToolCallMessagePartProps) {
  const s = String(status?.type ?? "complete");
  const mapped = s === "running" || s === "partial" ? "running" : s === "error" ? "error" : "success";
  let summary = toolName;
  if (args && typeof args === "object") {
    const keys = Object.keys(args as object);
    if (keys.length) {
      const first = JSON.stringify((args as Record<string, unknown>)[keys[0]]);
      summary = `${toolName} · ${keys[0]}=${first?.slice(0, 60) ?? ""}`;
    }
  }
  return (
    <ToolCallCard
      name={toolName}
      summary={summary}
      status={mapped}
      args={args}
      result={result}
      defaultOpen
      maxCodeHeight={280}
    />
  );
}

function UserMessage() {
  return (
    <MessagePrimitive.Root className="msg user">
      <MessagePrimitive.Parts />
    </MessagePrimitive.Root>
  );
}

function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="msg assistant">
      <div className="msg-avatar"><img src="/c4e-icon.png" alt="" /></div>
      <div className="msg-body">
        <div className="msg-meta">
          <b>C4E Agent</b>
          <span className="fold-tag">已完成 ✓</span>
        </div>
        <details className="fold-tag" style={{ display: "block", marginBottom: 8 }}>
          <summary>深度思考</summary>
          <div style={{ padding: "4px 0", color: "var(--text-secondary)" }}>
            <ThinkingLoader
              phases={["理解任务", "选择工具", "读取上下文", "生成回答"]}
              done
              doneLabel="已完成"
              size="sm"
              variant="plain"
            />
          </div>
        </details>
        <MessagePrimitive.Parts
          components={{
            tools: { Fallback: AuiToolCard },
          }}
        />
      </div>
    </MessagePrimitive.Root>
  );
}

function Composer() {
  const busy = useAuiState((s) => s.thread.isRunning);
  return (
    <div className="composer">
      <ComposerPrimitive.Root className="composer-box">
        <ComposerPrimitive.Input
          className="composer-input"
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
            <ComposerPrimitive.Cancel asChild>
              <button type="button" className="send-btn" title="停止">■</button>
            </ComposerPrimitive.Cancel>
          ) : (
            <ComposerPrimitive.Send asChild>
              <button type="submit" className="send-btn" title="发送">↑</button>
            </ComposerPrimitive.Send>
          )}
        </div>
      </ComposerPrimitive.Root>
      <div className="composer-foot">内容由 C4E Agent 生成 · 请核实重要信息</div>
    </div>
  );
}

type Props = { runtime: AssistantRuntime };

export default function AuiThread({ runtime }: Props) {
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ThreadPrimitive.Root className="messages">
        <ThreadPrimitive.Viewport>
          <ThreadPrimitive.Empty>
            <div style={{ margin: "auto", textAlign: "center", color: "var(--text-muted)" }}>
              <img src="/c4e-logo.png" alt="" style={{ height: 90, objectFit: "contain" }} />
              <p style={{ fontSize: 15, color: "var(--text)", marginTop: 16 }}>今天帮你做些什么？</p>
              <p>试试：算一下 123 乘以 456？</p>
              <p>或：列出当前工作区有哪些文件</p>
            </div>
          </ThreadPrimitive.Empty>
          <ThreadPrimitive.Messages
            components={{ UserMessage, AssistantMessage }}
          />
        </ThreadPrimitive.Viewport>
        <Composer />
      </ThreadPrimitive.Root>
    </AssistantRuntimeProvider>
  );
}
