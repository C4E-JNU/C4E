"use client";

import ToolTrace from "./ToolTrace";
import type { ToolPart } from "./types";

type Props = { traces: ToolPart[]; open: boolean; onToggle: () => void };

export default function TracePanel({ traces, open, onToggle }: Props) {
  return (
    <aside className={`trace-panel${open ? "" : " collapsed"}`}>
      <button className="trace-panel-head" onClick={onToggle}>
        <b>执行轨迹</b>
        <span className="count">{traces.length}</span>
        <span className="caret">{open ? "▸" : "◂"}</span>
      </button>
      {open && (
        <div className="trace-panel-body">
          {traces.length === 0 && <div className="empty-hint">工具调用会显示在这里</div>}
          {traces.map((t, i) => (
            <ToolTrace key={`${t.toolCallId || "t"}-${i}`} part={t} />
          ))}
        </div>
      )}
    </aside>
  );
}
