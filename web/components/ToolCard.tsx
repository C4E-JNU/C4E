"use client";

/**
 * 工具卡：按「渲染意图」分发，不按工具名分发。
 *
 * 依据 DSH：工具只需声明 generic / terminal / diff / search / read / web 六类意图，
 * 客户端一套组件覆盖全部工具；ZCode 给 80+ 个工具各写一个 renderer，抄不完也没必要。
 * 意图由后端声明（app/tools.py 的 TOOL_SPEC → GET /api/tools），前端不再硬编码
 * 工具名到中文名的映射表。
 */

import { useMemo, useState } from "react";
import type { ToolSpec } from "./api";

type Props = {
  name: string;
  spec?: ToolSpec;
  input?: unknown;
  output?: unknown;
  state?: string;
  errorText?: string;
};

const ICON: Record<string, string> = {
  terminal: ">_",
  diff: "±",
  search: "⌕",
  read: "▤",
  web: "⊕",
  generic: "•",
};

function asText(v: unknown): string {
  if (v == null) return "";
  if (typeof v === "string") return v;
  try {
    return JSON.stringify(v, null, 2);
  } catch {
    return String(v);
  }
}

function str(v: unknown): string {
  return typeof v === "string" ? v : v == null ? "" : asText(v);
}

function summarize(intent: string, input: Record<string, unknown>): string {
  switch (intent) {
    case "terminal": {
      const code = str(input.command) || str(input.code);
      const first = code.split("\n").find((l) => l.trim()) || "";
      return first.trim().slice(0, 72) || "python";
    }
    case "diff": {
      const path = str(input.path);
      if (input.old != null) {
        return path ? `${path} · 替换 ${str(input.old).length} 字符` : "";
      }
      const size = str(input.content).length;
      return path ? `${path}${size ? ` · ${size} 字符` : ""}` : "";
    }
    case "search": {
      const pattern = str(input.pattern);
      const path = str(input.path) || ".";
      return pattern ? `${pattern} @ ${path}` : "";
    }
    case "read":
    case "web": {
      const path = str(input.path) || str(input.url);
      const offset = str(input.offset);
      return path ? `${path}${offset && offset !== "0" ? ` · 从第 ${offset} 行` : ""}` : "";
    }
    default: {
      const first = Object.values(input).find((v) => typeof v === "string");
      return typeof first === "string" ? first.slice(0, 60) : "";
    }
  }
}

export default function ToolCard({ name, spec, input, output, state, errorText }: Props) {
  const intent = spec?.intent || "generic";
  const label = spec?.label || name;
  const args = (input && typeof input === "object" ? input : {}) as Record<string, unknown>;
  const running = state === "input-streaming" || state === "input-available" || !state;
  const failed = state === "output-error";

  const outputText = useMemo(() => (failed ? errorText || "执行失败" : asText(output)), [output, errorText, failed]);
  const summary = summarize(intent, args);
  const [open, setOpen] = useState(false);
  const [full, setFull] = useState(false);

  const body = useMemo(() => {
    const limit = full ? 4000 : 60;

    if (intent === "terminal") {
      const code = str(args.code) || outputText;
      const lines = code.split("\n");
      return (
        <pre className="tc-pre">
          {lines.slice(0, limit).join("\n")}
          {lines.length > limit && <span className="tc-more">…还有 {lines.length - limit} 行</span>}
        </pre>
      );
    }

    if (intent === "diff") {
      if (args.old != null) {
        const before = str(args.old).replace(/\n+$/, "").split("\n");
        const after = str(args.new).replace(/\n+$/, "").split("\n");
        return (
          <>
            {str(args.path) && <div className="tc-path">{str(args.path)}</div>}
            <pre className="tc-pre tc-del">
              {before.slice(0, limit).map((l) => `- ${l}`).join("\n")}
            </pre>
            <pre className="tc-pre tc-add">
              {after.slice(0, limit).map((l) => `+ ${l}`).join("\n")}
            </pre>
          </>
        );
      }
      const content = str(args.content) || outputText;
      const lines = content.replace(/\n+$/, "").split("\n");
      return (
        <>
          {str(args.path) && <div className="tc-path">{str(args.path)}</div>}
          <pre className="tc-pre tc-add">
            {lines.slice(0, limit).map((l, i) => `+ ${l}`).join("\n")}
            {lines.length > limit && `\n…还有 ${lines.length - limit} 行`}
          </pre>
        </>
      );
    }

    if (intent === "search") {
      const rows = outputText.split("\n").filter(Boolean);
      if (!rows.length) return <div className="tc-empty">{running ? "搜索中…" : "无匹配"}</div>;
      return (
        <div className="tc-hits">
          {rows.slice(0, limit).map((line, i) => {
            const m = /^(.*?):(\d+):\s?(.*)$/.exec(line);
            if (!m) return <div key={i} className="tc-hit-dim">{line}</div>;
            return (
              <div key={i} className="tc-hit">
                <span className="tc-hit-at">{m[1]}:{m[2]}</span>
                <span className="tc-hit-txt">{m[3]}</span>
              </div>
            );
          })}
        </div>
      );
    }

    if (intent === "read") {
      const lines = outputText.split("\n");
      return (
        <div className="tc-code">
          {lines.slice(0, limit).map((line, i) => (
            <div key={i} className="tc-code-row">
              <span className="tc-ln">{i + 1}</span>
              <span className="tc-lt">{line.replace(/^\s*\d+\s{2}/, "")}</span>
            </div>
          ))}
          {lines.length > limit && <div className="tc-more">…还有 {lines.length - limit} 行</div>}
        </div>
      );
    }

    if (intent === "web") {
      // web_search 返回 {sources:[{title,url,snippet}]}；把来源渲染成可点的清单，
      // 而不是让用户在一坨 JSON 里找链接。
      type Src = { title?: string; url: string; snippet?: string; publishedAt?: string };
      let sources: Src[] = [];
      let note = "";
      try {
        const parsed = JSON.parse(outputText) as { sources?: Src[]; error?: string };
        sources = parsed.sources || [];
        note = parsed.error || "";
      } catch {
        /* web_fetch 返回的是正文，不是 JSON */
      }
      if (sources.length > 0) {
        return (
          <div className="tc-sources">
            {sources.slice(0, 12).map((src, i) => (
              <a key={src.url + i} className="tc-source" href={src.url} target="_blank" rel="noreferrer">
                <span className="tc-src-no">{i + 1}</span>
                <span className="tc-src-txt">
                  <b>{src.title || src.url}</b>
                  <small>{host(src.url)}{src.snippet ? ` · ${src.snippet.slice(0, 90)}` : ""}</small>
                </span>
              </a>
            ))}
          </div>
        );
      }
      if (note) return <div className="tc-empty">{note}</div>;
      return <pre className="tc-pre">{outputText.slice(0, 4000)}</pre>;
    }

    return <pre className="tc-pre">{outputText.slice(0, 4000) || (running ? "调用中…" : "")}</pre>;
  }, [intent, args, outputText, running, full]);

  const hasBody = Boolean(outputText) || running || intent === "terminal" || intent === "diff";

  return (
    <div className={`tc tc-${intent}${failed ? " tc-fail" : ""}`}>
      <button
        type="button"
        className="tc-head"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
      >
        <span className="tc-ico" data-intent={intent}>{ICON[intent] || ICON.generic}</span>
        <span className="tc-label">{label}</span>
        {summary && <span className="tc-sum">{summary}</span>}
        {spec?.risk === "2" && <span className="tc-risk" title="可执行任意代码，默认需要授权">高风险</span>}
        <span className="tc-state">
          {running ? <span className="tc-dot run" title="执行中" /> :
            failed ? <span className="tc-dot err" title="失败" /> :
              <span className="tc-dot ok" title="完成" />}
        </span>
        {hasBody && <span className={`tc-chev${open ? " open" : ""}`}>›</span>}
      </button>

      {open && hasBody && (
        <div className="tc-body">
          {body}
          {!running && (outputText.split("\n").length > 60 || str(args.content).split("\n").length > 60) && (
            <button className="tc-full" onClick={() => setFull((v) => !v)}>
              {full ? "收起" : "展开全部"}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function host(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}
