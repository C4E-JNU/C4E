"use client";

import { useCallback, useEffect, useState } from "react";
import { API_URL } from "./api";
import type { FileNode } from "./types";

type Props = {
  onOpenFile: (path: string) => void;
  onToast: (msg: string) => void;
};

const FILE_ICON: Record<string, string> = {
  md: "▤", html: "◈", py: "◆", tsx: "◇", ts: "◇", js: "◇", json: "{}",
  yml: "≡", yaml: "≡", toml: "≡", txt: "▤", bat: "⌘", sh: "⌘", css: "◈",
};
const FILE_COLOR: Record<string, string> = {
  md: "#4aa8d8", html: "#e34c26", py: "#3572A5", tsx: "#3178c6", ts: "#3178c6",
  js: "#f1e05a", json: "#8a6d3b", yml: "#cb171e", toml: "#9c4221", css: "#563d7c",
};

type FlatFile = { name: string; path: string; ext: string };

export default function TracePanel({ onOpenFile, onToast }: Props) {
  const [files, setFiles] = useState<FlatFile[]>([]);
  const [tab, setTab] = useState<"产物" | "浏览器" | "变更">("产物");

  const loadFiles = useCallback(async () => {
    const top = await fetch(API_URL.tree("")).then((r) => r.json()).catch(() => ({ items: [] }));
    const out: FlatFile[] = [];
    for (const n of (top.items || []) as FileNode[]) {
      if (n.type === "file") {
        out.push({ name: n.name, path: n.path, ext: n.name.split(".").pop()?.toLowerCase() || "" });
      } else if (["app", "api", "web", "tests"].includes(n.name)) {
        const sub = await fetch(API_URL.tree(n.path)).then((r) => r.json()).catch(() => ({ items: [] }));
        for (const c of (sub.items || []) as FileNode[]) {
          if (c.type === "file") out.push({ name: c.name, path: c.path, ext: c.name.split(".").pop()?.toLowerCase() || "" });
        }
      }
    }
    setFiles(out);
  }, []);

  useEffect(() => { loadFiles(); }, [loadFiles]);

  function action(name: string) {
    if (name === "打开浏览器") { setTab("浏览器"); onToast("浏览器预览面板已打开（示例视图）"); }
    if (name === "查看文件夹") onToast("工作区文件已在左侧树中展示");
    if (name === "查看变更") { setTab("变更"); onToast("git 变更视图（示例）"); }
    if (name === "打开终端") onToast("终端面板需在桌面版接入；Web 版暂以提示代替");
  }

  return (
    <aside className="right-panel">
      <div className="panel-tabs">
        <button className={`panel-tab${tab === "产物" ? " active" : ""}`} onClick={() => setTab("产物")}>C4E Agent</button>
        <button className="panel-tab" onClick={() => onToast("新标签页（占位）")}>新标签 <span className="tab-x">×</span></button>
        <button className="panel-add" title="新标签" onClick={() => onToast("新标签页（占位）")}>＋</button>
        <button className="icon-btn" style={{ marginLeft: "auto" }} title="分屏" onClick={() => onToast("分屏视图（占位）")}>▣</button>
      </div>

      <div className="panel-body">
        <button className="panel-action" onClick={() => action("打开浏览器")}><span className="pa-ico">🌐</span>打开浏览器</button>
        <button className="panel-action" onClick={() => action("查看文件夹")}><span className="pa-ico">📁</span>查看文件夹</button>
        <button className="panel-action" onClick={() => action("查看变更")}><span className="pa-ico">⇄</span>查看变更</button>
        <button className="panel-action" onClick={() => action("打开终端")}><span className="pa-ico">⌨</span>打开终端</button>

        {tab === "产物" && (
          <div className="panel-section">
            <div className="panel-section-title">产物 <span className="sec-count">({files.length})</span> ▾</div>
            {files.map((f) => (
              <button key={f.path} className="file-row" onClick={() => onOpenFile(f.path)} title={f.path}>
                <span className="file-ico" style={{ color: FILE_COLOR[f.ext] || "#888" }}>{FILE_ICON[f.ext] || "·"}</span>
                <span>{f.name}</span>
                <span className="file-ext">{f.ext}</span>
              </button>
            ))}
            {files.length === 0 && <div className="empty-hint">工作区暂无文件</div>}
          </div>
        )}

        {tab === "浏览器" && (
          <div className="panel-section" style={{ padding: "16px" }}>
            <div style={{ color: "var(--text-secondary)", fontSize: "var(--fs-sm)", lineHeight: 1.8 }}>
              浏览器预览面板<br />
              <small>桌面版可通过 WebView2 嵌入实际页面；Web 版此处为占位视图。</small>
            </div>
          </div>
        )}

        {tab === "变更" && (
          <div className="panel-section" style={{ padding: "16px" }}>
            <div style={{ color: "var(--text-secondary)", fontSize: "var(--fs-sm)", lineHeight: 1.8 }}>
              变更视图（示例）<br />
              <small>集成 git diff 后在此显示工作区改动。</small>
            </div>
          </div>
        )}
      </div>
    </aside>
  );
}
