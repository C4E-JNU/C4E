"use client";

/**
 * 文件悬浮窗 —— 按文件类型换渲染器，而不是一律当纯文本。
 *
 *  图片 / 音视频 / PDF   → <img> <video> <audio> <iframe>，走 /api/files/raw
 *  Markdown             → 排版后预览（可切源码）
 *  HTML / SVG           → sandbox iframe 预览（不给 same-origin，脚本跑不出去）
 *  CSV / TSV            → 表格
 *  JSON                 → 格式化
 *  其他文本             → 代码块（着色 + 行号 + 复制）
 *  二进制               → 只报类型和大小，给下载
 *
 * root = 文件所属分组目录，读取按分组解析相对路径（不同分组同名文件互不干扰）。
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { API_BASE, API_URL } from "./api";
import { MessageText } from "./zcode/MessageText";
import { Icon } from "./icons";

type Props = { path: string | null; root?: string; onClose: () => void };
const LIMIT = 400;
/** 预览型文件（图片/PDF…）不需要读文本，但 markdown/html 预览要一次拿够行数 */
const PREVIEW_LINES = 4000;

const IMAGE = new Set(["png", "jpg", "jpeg", "gif", "webp", "avif", "bmp", "ico", "svg"]);
const VIDEO = new Set(["mp4", "webm", "mov", "m4v", "ogv"]);
const AUDIO = new Set(["mp3", "wav", "ogg", "m4a", "flac", "aac"]);
const CODE_LANG: Record<string, string> = {
  py: "python", ts: "typescript", tsx: "tsx", js: "javascript", jsx: "jsx",
  json: "json", yml: "yaml", yaml: "yaml", toml: "toml", ini: "ini", cfg: "ini",
  css: "css", scss: "scss", html: "html", htm: "html", sh: "bash", bat: "bat",
  sql: "sql", go: "go", rs: "rust", java: "java", c: "c", h: "c", cpp: "cpp",
  md: "markdown", markdown: "markdown", xml: "xml", svg: "xml", tex: "latex",
  r: "r", rb: "ruby", php: "php", kt: "kotlin", swift: "swift", dockerfile: "docker",
};

type Kind = "image" | "video" | "audio" | "pdf" | "markdown" | "html" | "svg" | "table" | "json" | "code" | "binary";

function extOf(name: string): string {
  const i = name.lastIndexOf(".");
  return i < 0 ? "" : name.slice(i + 1).toLowerCase();
}

function kindOf(name: string): Kind {
  const e = extOf(name);
  if (IMAGE.has(e)) return e === "svg" ? "svg" : "image";
  if (VIDEO.has(e)) return "video";
  if (AUDIO.has(e)) return "audio";
  if (e === "pdf") return "pdf";
  if (e === "md" || e === "markdown") return "markdown";
  if (e === "html" || e === "htm") return "html";
  if (e === "csv" || e === "tsv") return "table";
  if (e === "json") return "json";
  if (e in CODE_LANG || e === "" || e === "txt" || e === "log" || e === "env") return "code";
  return "binary";
}

function kb(n: number): string {
  if (!n) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

/** CSV → 行列。分隔符按扩展名，引号内的分隔符不算切分（够用的最小实现） */
function parseDelimited(text: string, sep: string, maxRows = 400): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"') {
        if (text[i + 1] === '"') { cell += '"'; i++; } else quoted = false;
      } else cell += c;
      continue;
    }
    if (c === '"') { quoted = true; continue; }
    if (c === sep) { row.push(cell); cell = ""; continue; }
    if (c === "\n") {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
      if (rows.length >= maxRows) return rows;
      continue;
    }
    if (c === "\r") continue;
    cell += c;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  return rows;
}

export default function FileModal({ path, root, onClose }: Props) {
  const kind = useMemo(() => (path ? kindOf(path) : "code"), [path]);
  const [content, setContent] = useState("");
  const [total, setTotal] = useState(0);
  const [size, setSize] = useState(0);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  /** markdown/html 的双视图：默认预览，点“源码”看原文 */
  const [source, setSource] = useState(false);

  const needsText = kind !== "image" && kind !== "pdf" && kind !== "video" && kind !== "audio" && kind !== "binary";
  const rawUrl = path
    ? `${API_BASE}/files/raw?path=${encodeURIComponent(path)}${root ? `&root=${encodeURIComponent(root)}` : ""}`
    : "";
  const downloadUrl = rawUrl ? `${rawUrl}&download=1` : "";

  useEffect(() => {
    setOffset(0);
    setCopied(false);
    setError("");
    setSource(false);
    setContent("");
  }, [path]);

  useEffect(() => {
    if (!path || !needsText) return;
    let alive = true;
    // 预览型（md/html）一次读够；代码型按 400 行分页
    const limit = kind === "markdown" || kind === "html" ? PREVIEW_LINES : LIMIT;
    fetch(API_URL.read(path, offset, limit, root))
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
  }, [path, offset, root, kind, needsText]);

  useEffect(() => {
    if (!path) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [path, onClose]);

  const pretty = useMemo(() => {
    if (kind !== "json") return content;
    try {
      return JSON.stringify(JSON.parse(content), null, 2);
    } catch {
      return content;
    }
  }, [content, kind]);

  const fence = useMemo(() => {
    // 内容里出现过几个反引号，围栏就比它多两个，避免把代码块截断
    const longest = (content.match(/`+/g) || []).reduce((m, s) => Math.max(m, s.length), 0);
    return "`".repeat(Math.max(3, longest + 2));
  }, [content]);

  const copyAll = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(kind === "json" ? pretty : content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch { /* 剪贴板权限被拒时静默，不做假成功 */ }
  }, [content, kind, pretty]);

  if (!path) return null;
  const name = path.split("/").pop() || path;
  const ext = extOf(name);
  const canToggle = kind === "markdown" || kind === "html" || kind === "svg";
  const showSource = source || !canToggle;

  return (
    <div
      className="modal-mask"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className={`modal-card ${kind === "image" || kind === "pdf" || kind === "video" ? "wide" : ""}`} role="dialog" aria-label={name}>
        <div className="modal-head">
          <div className="modal-title">
            <b title={path}>{name}</b>
            <small title={root ? `${root}/${path}` : path}>
              {ext ? `${ext.toUpperCase()} · ` : ""}
              {path}
              {size > 0 && ` · ${kb(size)}`}
              {total > 0 && needsText && ` · ${total} 行`}
            </small>
          </div>
          <div className="modal-ops">
            {canToggle && (
              <div className="seg">
                <button className={!source ? "on" : ""} onClick={() => setSource(false)}>预览</button>
                <button className={source ? "on" : ""} onClick={() => setSource(true)}>源码</button>
              </div>
            )}
            {needsText && (
              <button className="zc-btn" onClick={copyAll}>{copied ? "已复制" : "复制"}</button>
            )}
            <a className="zc-btn" href={downloadUrl} download={name} title="下载原文件">下载</a>
            <button className="icon-btn" onClick={onClose} title="关闭">×</button>
          </div>
        </div>

        <div className={`modal-body kind-${kind}`}>
          {error ? (
            <div className="empty-hint" style={{ padding: 40 }}>{error}</div>
          ) : kind === "image" ? (
            <div className="img-view"><img src={rawUrl} alt={name} /></div>
          ) : kind === "video" ? (
            <div className="img-view"><video src={rawUrl} controls /></div>
          ) : kind === "audio" ? (
            <div className="audio-view"><audio src={rawUrl} controls /></div>
          ) : kind === "pdf" ? (
            <iframe className="pdf-view" src={rawUrl} title={name} />
          ) : kind === "binary" ? (
            <div className="empty-hint" style={{ padding: 40 }}>
              这个格式没法预览（{ext ? `.${ext}` : "无扩展名"}，{kb(size)}）。
              <br />用上面的「下载」拿原文件。
            </div>
          ) : kind === "markdown" && !showSource ? (
            <div className="md-view"><MessageText text={content} /></div>
          ) : kind === "html" && !showSource ? (
            // 不给 allow-same-origin：脚本能跑，但拿不到父页面的存储与 DOM
            <iframe
              className="html-view"
              title={name}
              sandbox="allow-scripts allow-popups"
              srcDoc={content}
            />
          ) : kind === "svg" && !showSource ? (
            <div className="img-view"><img src={rawUrl} alt={name} /></div>
          ) : kind === "table" ? (
            <div className="table-view">
              {(() => {
                const rows = parseDelimited(content, ext === "tsv" ? "\t" : ",");
                if (!rows.length) return <div className="empty-hint">空文件</div>;
                const [head, ...body] = rows;
                return (
                  <table>
                    <thead>
                      <tr>{head.map((c, i) => <th key={i}>{c}</th>)}</tr>
                    </thead>
                    <tbody>
                      {body.map((r, ri) => (
                        <tr key={ri}>
                          {head.map((_, ci) => <td key={ci}>{r[ci] ?? ""}</td>)}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                );
              })()}
            </div>
          ) : (
            // 代码类（含 JSON）：交给 markdown 代码块渲染，白拿着色、行号和复制
            <div className="md-view">
              <MessageText
                text={`${fence}${CODE_LANG[ext] || ""}\n${kind === "json" ? pretty : content}\n${fence}`}
              />
            </div>
          )}
        </div>

        {needsText && kind === "code" && (
          <div className="modal-foot">
            <button disabled={offset === 0} onClick={() => setOffset((o) => Math.max(0, o - LIMIT))}>
              <Icon name="chevronRight" size={13} className="flip-x" />
              上一段
            </button>
            <button disabled={offset + LIMIT >= total} onClick={() => setOffset((o) => o + LIMIT)}>
              下一段
              <Icon name="chevronRight" size={13} />
            </button>
            <span style={{ marginLeft: "auto" }}>
              {total > 0 ? `第 ${offset + 1}–${Math.min(offset + LIMIT, total)} 行` : ""}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
