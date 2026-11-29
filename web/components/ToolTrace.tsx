"use client";

import { useState } from "react";
import type { ToolPart } from "./types";

type Props = { part: ToolPart };

function pretty(value: unknown): string {
  if (value === undefined) return "(尚无内容)";
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

export default function ToolTrace({ part }: Props) {
  const [expanded, setExpanded] = useState(true);
  const name = part.toolName || part.type.replace(/^tool-/, "");
  const done = part.state === "output-available" || part.output !== undefined;
  const failed = part.state === "output-error";
  const id = part.toolCallId || "-";

  return (
    <div className={`trace${done ? " done" : ""}${failed ? " failed" : ""}`}>
      <button className="trace-head" onClick={() => setExpanded((v) => !v)}>
        <span className="trace-icon">{failed ? "!" : done ? "✓" : "↻"}</span>
        <span className="trace-name">{name}</span>
        <code className="trace-id">{id.slice(0, 12)}</code>
        <span className="trace-state">{part.state || "input-available"}</span>
        <span className="trace-caret">{expanded ? "▾" : "▸"}</span>
      </button>
      {expanded && (
        <div className="trace-body">
          <div className="trace-block">
            <div className="trace-label">输入参数 <span>INPUT</span></div>
            <pre>{pretty(part.input)}</pre>
          </div>
          <div className="trace-block">
            <div className="trace-label">返回结果 <span>OUTPUT</span></div>
            <pre>{done ? pretty(part.output) : "等待工具返回…"}</pre>
          </div>
        </div>
      )}
    </div>
  );
}
