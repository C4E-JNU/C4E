"use client";

import { useEffect, useMemo, useState } from "react";
import { API_URL } from "./api";

type Props = { path: string | null; root?: string; onClose: () => void };
const LIMIT = 400;

function kb(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

/** 文件悬浮窗：居中卡片，行号 gutter，纯文本渲染，分段读取大文件。
 *  root = 文件所属分组目录，读取按分组解析相对路径（不同分组同名文件互不干扰）。
 */
export default function FileModal({ path, root, onClose }: Props) {
  const [content, setContent] = useState("");
  const [total, setTotal] = useState(0);
  const [size, setSize] = useState(0);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    setOffset(0);
    setCopied(false);
    setError("");
  }, [path]);

  useEffect(() => {
    if (!path) return;
    let alive = true;
    fetch(API_URL.read(path, offset, LIMIT, root))
      .then((r) => r.json())
      .then((d) => {
        if (!alive) return;
        if (d.error) {
          setError(d.error);
          setContent("");
          setTotal(0);
          setSize(0);
          return;
        }
        setError("");
        setContent(d.content ?? "");
        setTotal(d.total ?? 0);
        setSize(d.size ?? 0);
      })
      .catch((e) => setError(`读取失败：${e}`));
    return () => { alive = false; };
  }, [path, offset, root]);

  useEffect(() => {
    if (!path) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [path, onClose]);

  const lines = useMemo(() => content.split("\n"), [content]);
  const gutter = useMemo(
    () => Array.from({ length: lines.length }, (_, i) => offset + i + 1),
    [lines.length, offset],
  );

  if (!path) return null;
  const name = path.split("/").pop() || path;

  async function copyAll() {
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch { /* 忽略剪贴板权限错误 */ }
  }

  return (
    <div
      className="modal-mask"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="modal-card" role="dialog" aria-label={name}>
        <div className="modal-head">
          <div>
            <b title={path}>{name}</b>
            <small title={root ? `${root}/${path}` : path}>
              {path}
              {total > 0 && ` · 共 ${total} 行 · ${kb(size)}`}
            </small>
          </div>
          <button className="zc-btn" onClick={copyAll}>{copied ? "已复制" : "复制"}</button>
          <button className="icon-btn" onClick={onClose} title="关闭">×</button>
        </div>

        <div className="modal-body">
          {error ? (
            <div className="empty-hint" style={{ padding: 40 }}>{error}</div>
          ) : (
            <div className="code-view">
              <div className="code-gutter">
                {gutter.map((n) => <div key={n}>{n}</div>)}
              </div>
              <pre className="code-lines">{content}</pre>
            </div>
          )}
        </div>

        <div className="modal-foot">
          <button disabled={offset === 0} onClick={() => setOffset((o) => Math.max(0, o - LIMIT))}>
            ← 上一段
          </button>
          <button disabled={offset + LIMIT >= total} onClick={() => setOffset((o) => o + LIMIT)}>
            下一段 →
          </button>
          <span style={{ marginLeft: "auto" }}>
            {total > 0 ? `第 ${offset + 1}–${Math.min(offset + LIMIT, total)} 行` : ""}
          </span>
        </div>
      </div>
    </div>
  );
}
