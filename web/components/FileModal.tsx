"use client";

import { useEffect, useState } from "react";
import { API_URL } from "./api";

type Props = { path: string | null; onClose: () => void };
const LIMIT = 200;

export default function FileModal({ path, onClose }: Props) {
  const [content, setContent] = useState("");
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    setOffset(0);
  }, [path]);

  useEffect(() => {
    if (!path) return;
    fetch(API_URL.read(path, offset, LIMIT))
      .then((r) => r.json())
      .then((d) => {
        setContent(d.content || d.error || "(空文件)");
        setTotal(d.total || 0);
      })
      .catch((e) => setContent(`读取失败：${e}`));
  }, [path, offset]);

  useEffect(() => {
    if (!path) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [path, onClose]);

  if (!path) return null;

  return (
    <div
      className="modal-mask"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="modal-card">
        <div className="modal-head">
          <div>
            <b>{path}</b>
            <small>
              共 {total} 行 · 第 {offset + 1}–{Math.min(offset + LIMIT, total)} 行
            </small>
          </div>
          <button className="icon-btn" onClick={onClose} title="关闭">×</button>
        </div>
        <div className="modal-body">
          <pre>{content}</pre>
        </div>
        <div className="modal-foot">
          <button disabled={offset === 0} onClick={() => setOffset((o) => Math.max(0, o - LIMIT))}>
            ← 上一段
          </button>
          <span>OFFSET {offset}</span>
          <button disabled={offset + LIMIT >= total} onClick={() => setOffset((o) => o + LIMIT)}>
            下一段 →
          </button>
        </div>
      </div>
    </div>
  );
}
