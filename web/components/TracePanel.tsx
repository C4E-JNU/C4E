"use client";

import { useEffect, useState } from "react";
import { API_URL } from "./api";
import type { FileNode } from "./types";

type Props = { onOpenFile: (path: string) => void };

function flatten(nodes: FileNode[], depth = 0, out: FileNode[] = []): FileNode[] {
  for (const n of nodes) {
    if (n.type === "file") out.push(n);
    if (depth < 2) flatten([], depth + 1, out);
  }
  return out;
}

const FILE_ICON: Record<string, string> = {
  md: "▤", html: "◈", py: "◆", tsx: "◇", ts: "◇", js: "◇", json: "{}",
};

export default function TracePanel({ onOpenFile }: Props) {
  const [files, setFiles] = useState<FileNode[]>([]);

  useEffect(() => {
    fetch(API_URL.tree(""))
      .then((r) => r.json())
      .then((d) => setFiles((d.items || []).filter((n: FileNode) => n.type === "file")))
      .catch(() => {});
  }, []);

  void flatten;

  function iconFor(name: string): string {
    const ext = name.split(".").pop()?.toLowerCase() || "";
    return FILE_ICON[ext] || "·";
  }

  return (
    <aside className="right-panel">
      <div className="panel-tabs">
        <button className="panel-tab active">C4E Agent</button>
        <button className="panel-tab">新标签 <span className="tab-x">×</span></button>
        <button className="panel-add" title="新标签">＋</button>
        <button className="icon-btn" style={{ marginLeft: "auto" }} title="分屏">▣</button>
      </div>

      <div className="panel-body">
        <button className="panel-action"><span className="pa-ico">🌐</span>打开浏览器</button>
        <button className="panel-action"><span className="pa-ico">📁</span>查看文件夹</button>
        <button className="panel-action"><span className="pa-ico">⇄</span>查看变更</button>
        <button className="panel-action"><span className="pa-ico">⌨</span>打开终端</button>

        <div className="panel-section">
          <div className="panel-section-title">产物 ({files.length})</div>
          {files.map((f) => (
            <button key={f.path} className="file-row" onClick={() => onOpenFile(f.path)}>
              <span className="file-ico">{iconFor(f.name)}</span>
              <span>{f.name}</span>
            </button>
          ))}
        </div>
      </div>
    </aside>
  );
}
