"use client";

/**
 * 对话视图 —— 不使用 assistant-ui。
 *
 * 依据：ZCode packages/ui/package.json 里没有 assistant-ui，它用的是
 * ai@6 的 useChat + 自己那份 ai-elements/message.tsx（源自 vercel/ai-elements）。
 * 这里照同一条路线：AI SDK useChat 管流与状态，渲染由本项目按 ZCode 的结构拼。
 */

import { useChat } from "@ai-sdk/react";
import { DefaultChatTransport, type UIMessage } from "ai";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { API_URL } from "./api";
import type { Approval, ContextInfo, PermissionPreset, PermissionState, ToolSpec } from "./api";
import { ApprovalDock, PermissionPicker } from "./Permissions";
import { MessageText } from "./zcode/MessageText";
import { Icon } from "./icons";
import { Reasoning, ReasoningContent, ReasoningTrigger } from "./zcode/ai-elements/reasoning";
import ToolCard from "./ToolCard";
import { SubagentPanel, type SubagentData } from "./SubagentPanel";

type Props = {
  id: string;
  model?: string;
  initialMessages?: UIMessage[];
  onFirstMessage?: (text: string) => void;
  onTurnEnd?: () => void;
  onOpenFile?: (path: string) => void;
  /** 工具注册表（来自 /api/tools）：卡片按 intent 分发，不再硬编码工具名 */
  toolSpecs?: ToolSpec[];
  /** 上下文占用：页脚显示"还剩多少额度"，压缩触发时能解释原因 */
  context?: ContextInfo | null;
  /** 点上下文条 → 打开设置里的「上下文与压缩」，参数全部可改 */
  onOpenContext?: () => void;
  /** 流断了但服务端已经存了进度：重新拉一次事件派生结果 */
  onResync?: () => void;
  /** 当前任务所属分组的目录：@ 引用从这里取文件列表 */
  fileRoot?: string;
};

const S = (d: string) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}
    strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d={d} />
  </svg>
);

const ICON = {
  plus: S("M12 5v14M5 12h14"),
  arrowUp: S("M12 19V5M6 11l6-6 6 6"),
  stop: S("M8 8h8v8H8z"),
  calc: S("M5 3h14v18H5zM8 7h8M8 12h2M12 12h2M16 12h.01M8 16h2M12 16h2M16 16h.01"),
  files: S("M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"),
  code: S("M8 8 4 12l4 4M16 8l4 4-4 4"),
  doc: S("M7 3h7l4 4v14H7zM14 3v4h4"),
};

const CHIPS = [
  { icon: ICON.calc, label: "算一下", prompt: "帮我算一下 123 乘以 456 等于多少" },
  { icon: ICON.files, label: "列工作区文件", prompt: "列出当前工作区有哪些文件" },
  { icon: ICON.code, label: "跑一段代码", prompt: "写一段 Python 计算出前 20 个斐波那契数并运行" },
  { icon: ICON.doc, label: "读文件总结", prompt: "读取工作区里的 README 并总结要点" },
];

function greeting(): string {
  const h = new Date().getHours();
  if (h < 5) return "夜深了，还在忙吗";
  if (h < 11) return "早上好，今天想做点什么";
  if (h < 13) return "中午好，需要我帮点什么";
  if (h < 18) return "下午好，我们开始吧";
  if (h < 23) return "晚上好，今天想做点什么";
  return "夜深了，别忘了休息";
}

/* ---------------- 单个 part ---------------- */

function AssistantParts({
  message,
  onOpenFile,
  specs,
}: {
  message: UIMessage;
  onOpenFile?: (p: string) => void;
  specs?: ToolSpec[];
}) {
  const streaming = message.parts.some(
    (p) => p.type === "text" && typeof (p as { state?: string }).state === "string" &&
      (p as { state?: string }).state === "streaming",
  );

  return (
    <>
      {message.parts.map((part, i) => {
        const key = `${message.id}-${i}`;

        if (part.type === "text") {
          return <MessageText key={key} text={part.text} streaming={streaming} onOpenFile={onOpenFile} />;
        }

        if (part.type === "reasoning") {
          const p = part as { text: string; state?: string };
          const isStreaming = p.state === "streaming";
          return (
            <Reasoning key={key} isStreaming={isStreaming} defaultOpen={false}>
              <ReasoningTrigger streamingText={p.text} />
              <ReasoningContent>{p.text}</ReasoningContent>
            </Reasoning>
          );
        }

        if (part.type === "dynamic-tool" || part.type.startsWith("tool-")) {
          const p = part as unknown as {
            type: string;
            toolName?: string;
            input?: unknown;
            output?: unknown;
            state?: string;
            errorText?: string;
          };
          const name = p.toolName || part.type.replace(/^tool-/, "");
          return (
            <ToolCard
              key={key}
              name={name}
              spec={specs?.find((s) => s.name === name)}
              input={p.input}
              output={p.output}
              state={p.state}
              errorText={p.errorText}
            />
          );
        }

        // 自定义 data part：目前只有子智能体面板用到（data-subagent）。
        // AI SDK 把 data-* 帧原样放进 parts，按 type 分发而不是穷举。
        if (part.type.startsWith("data-")) {
          const p = part as unknown as { type: string; data?: unknown };
          if (part.type === "data-subagent" && p.data && typeof p.data === "object") {
            return <SubagentPanel key={key} data={p.data as SubagentData} />;
          }
          return null;
        }

        return null;
      })}
    </>
  );
}

/** 一条消息上的操作：都只在鼠标悬停时出现，不占版面 */
function MsgOps({
  text,
  onCopy,
  onRegenerate,
  onEdit,
}: {
  text: string;
  onCopy: (t: string) => void;
  onRegenerate?: () => void;
  onEdit?: () => void;
}) {
  return (
    <div className="msg-ops">
      <button type="button" onClick={() => onCopy(text)} title="复制全文">复制</button>
      {onEdit && <button type="button" onClick={onEdit} title="把这段放回输入框改一改再发">编辑</button>}
      {onRegenerate && (
        <button type="button" onClick={onRegenerate} title="丢掉这条回复，重新生成">重新生成</button>
      )}
    </div>
  );
}

function MessageRow({
  message,
  onOpenFile,
  specs,
  onCopy,
  onRegenerate,
  onEdit,
}: {
  message: UIMessage;
  onOpenFile?: (p: string) => void;
  specs?: ToolSpec[];
  onCopy: (t: string) => void;
  onRegenerate?: () => void;
  onEdit?: () => void;
}) {
  const full = message.parts
    .filter((p) => p.type === "text")
    .map((p) => (p as { text: string }).text)
    .join("\n");
  if (message.role === "user") {
    return (
      <div className="msg user">
        {/* 用户气泡也要走 markdown：粘一段代码或 `**重点**` 时不该把语法原样显示出来 */}
        <div className="bubble-user">
          <MessageText text={full} onOpenFile={onOpenFile} variant="user" />
        </div>
        <MsgOps text={full} onCopy={onCopy} onEdit={onEdit} />
      </div>
    );
  }
  return (
    <div className="msg assistant">
      <div className="msg-avatar"><img src="/c4e-icon.png" alt="" /></div>
      <div className="msg-body">
        <AssistantParts message={message} onOpenFile={onOpenFile} specs={specs} />
        {full.trim() && (
          <MsgOps text={full} onCopy={onCopy} onRegenerate={onRegenerate} />
        )}
      </div>
    </div>
  );
}

/* ---------------- 输入框 ---------------- */

/** 模型下拉：原来是个带 ▾ 却点不动的假按钮，现在真能换（写设置 → 下一轮重建 agent） */
function ModelPicker({ model, onPicked }: { model?: string; onPicked: (v: string) => void }) {
  const [open, setOpen] = useState(false);
  const [options, setOptions] = useState<{ value: string; label: string }[]>([]);
  const boxRef = useRef<HTMLSpanElement>(null);
  const current = (model || "deepseek-chat").split(":").pop() as string;

  useEffect(() => {
    if (!open || options.length) return;
    fetch(API_URL.settingsSchema, { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { schema?: { key: string; options?: [string, string][] }[] }) => {
        const item = (d.schema || []).find((i) => i.key === "model.name");
        setOptions(
          (item?.options || []).map(([value, label]) => ({ value, label })),
        );
      })
      .catch(() => setOptions([]));
  }, [open, options.length]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [open]);

  async function pick(value: string) {
    setOpen(false);
    onPicked(value);
    try {
      await fetch(API_URL.settings, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ "model.name": value }),
      });
    } catch { /* 失败就保持界面原值，下一轮状态会纠正 */ }
  }

  return (
    <span className="model-pick" ref={boxRef}>
      <button type="button" className="pill model" onClick={() => setOpen((v) => !v)} title="切换模型">
        {current}
        <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth={2}>
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
      {open && (
        <div className="model-menu">
          {(options.length ? options : [{ value: current, label: current }]).map((o) => (
            <button
              key={o.value}
              className={o.value === current ? "on" : ""}
              onClick={() => pick(o.value)}
            >
              {o.label}
              {o.value === current && <Icon name="check" size={13} className="tick" />}
            </button>
          ))}
          <div className="model-menu-foot">改的是全局参数，下一轮生效</div>
        </div>
      )}
    </span>
  );
}

/** @ 引用：点 + 选一个分组里的文件，插进正文。后端会把它当"要读的文件"看待 */
function FileMention({
  root,
  onPick,
}: {
  root?: string;
  onPick: (path: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<{ path: string; name: string }[]>([]);
  const [q, setQ] = useState("");
  const boxRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    fetch(API_URL.recent(root, 5, 200), { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { items?: { path: string; name: string; type: string }[] }) =>
        setItems((d.items || []).filter((f) => f.type !== "dir").slice(0, 60)),
      )
      .catch(() => setItems([]));
  }, [open, root]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [open]);

  const shown = items.filter((f) => f.path.toLowerCase().includes(q.trim().toLowerCase()));

  return (
    <span className="mention" ref={boxRef}>
      <button
        type="button"
        className="pill"
        title="引用分组里的文件"
        onClick={() => setOpen((v) => !v)}
      >
        {ICON.plus}
      </button>
      {open && (
        <div className="mention-menu">
          <input
            autoFocus
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="筛选文件…"
            onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}
          />
          <div className="mention-list">
            {shown.length === 0 && <div className="empty-hint">这个分组里还没有文件</div>}
            {shown.map((f) => (
              <button
                key={f.path}
                onClick={() => { onPick(f.path); setOpen(false); setQ(""); }}
                title={f.path}
              >
                {f.path}
              </button>
            ))}
          </div>
        </div>
      )}
    </span>
  );
}

function Composer({
  value,
  onChange,
  onSend,
  onStop,
  busy,
  model,
  compact,
  perm,
  onPerm,
  root,
  onModelPicked,
}: {
  value: string;
  onChange: (v: string) => void;
  onSend: () => void;
  onStop: () => void;
  busy: boolean;
  model?: string;
  compact?: boolean;
  perm: PermissionState | null;
  onPerm: (mode: PermissionPreset["mode"], approval: PermissionPreset["approval"]) => void;
  root?: string;
  onModelPicked: (v: string) => void;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [value]);

  function insertMention(path: string) {
    const el = ref.current;
    const token = `@${path} `;
    if (!el) {
      onChange(`${value}${value && !value.endsWith(" ") ? " " : ""}${token}`);
      return;
    }
    const start = el.selectionStart ?? value.length;
    const end = el.selectionEnd ?? value.length;
    const next = `${value.slice(0, start)}${token}${value.slice(end)}`;
    onChange(next);
    window.requestAnimationFrame(() => {
      el.focus();
      const pos = start + token.length;
      el.setSelectionRange(pos, pos);
    });
  }

  return (
    <div className="composer">
      <div className="composer-box">
        <textarea
          ref={ref}
          className="composer-input"
          value={value}
          rows={compact ? 1 : 2}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              onSend();
            }
          }}
          placeholder="向 C4E 提问，Enter 发送，Shift+Enter 换行"
        />
        <div className="composer-bar">
          <FileMention root={root} onPick={insertMention} />
          <PermissionPicker value={perm} onChange={onPerm} />
          <span className="spacer" />
          <ModelPicker model={model} onPicked={onModelPicked} />
          {busy ? (
            <button type="button" className="send-btn" title="停止" onClick={onStop}>{ICON.stop}</button>
          ) : (
            <button type="button" className="send-btn" title="发送" onClick={onSend} disabled={!value.trim()}>
              {ICON.arrowUp}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

/* ---------------- 主体 ---------------- */

/** 上下文页脚：让"什么时候会开始忘事"变成可见的数字，而不是突然报错 */
function ContextBar({ info, busy, onOpen }: { info?: ContextInfo | null; busy: boolean; onOpen?: () => void }) {
  if (!info) return null;
  const pct = Math.min(100, Math.round((info.ratio || 0) * 100));
  const k = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));
  const trigger = info.triggerTokens ? k(info.triggerTokens) : "80%";
  const tip = `到 ${trigger} tokens 触发压缩（${info.strategy || "summary"}）；记忆占 ${info.memTokens ?? 0}。点击调整预算与压缩方式。`;
  return (
    <div className="ctx-bar" title={tip} onClick={onOpen} role={onOpen ? "button" : undefined}>
      <span className="ctx-track"><span className="ctx-fill" style={{ width: `${pct}%` }} /></span>
      <span className="ctx-num">{k(info.tokens)} / {k(info.budget)}</span>
      <span className="ctx-turn">{info.messages} 条消息</span>
      {Boolean(info.memTokens) && <span className="ctx-mem">记忆 {k(info.memTokens || 0)}</span>}
      {busy && <span className="ctx-live">生成中</span>}
    </div>
  );
}

export default function ChatView({
  id,
  model,
  initialMessages,
  onFirstMessage,
  onTurnEnd,
  onOpenFile,
  toolSpecs,
  context,
  onOpenContext,
  onResync,
  fileRoot,
}: Props) {
  const transport = useMemo(() => new DefaultChatTransport({ api: API_URL.chat }), []);
  const { messages, sendMessage, status, stop, error, regenerate } = useChat({
    id,
    messages: initialMessages,
    transport,
    onFinish: () => onTurnEnd?.(),
  });
  const [input, setInput] = useState("");
  const [perm, setPerm] = useState<PermissionState | null>(null);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  /** 用户刚在输入框里换的模型：先本地生效，免得等下一次 /api/status 轮询才变 */
  const [modelNow, setModelNow] = useState(model);
  const [toast, setToast] = useState("");

  const copyText = useCallback(async (t: string) => {
    try {
      await navigator.clipboard.writeText(t);
      setToast("已复制");
    } catch {
      setToast("复制失败：浏览器不给剪贴板权限");
    }
    window.setTimeout(() => setToast(""), 1600);
  }, []);

  const busy = status === "streaming" || status === "submitted";

  const loadPerm = useCallback(async () => {
    try {
      const d: PermissionState = await fetch(API_URL.permissions(id), { cache: "no-store" }).then((r) => r.json());
      setPerm(d);
    } catch {
      setPerm(null);
    }
  }, [id]);

  useEffect(() => {
    void loadPerm();
  }, [loadPerm]);

  // 审批队列：生成中 1.2s 轮询一次；空闲时放慢。刷新页面后也能看到还没处理的请求。
  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const d = await fetch(API_URL.approvals(id), { cache: "no-store" }).then((r) => r.json());
        if (alive) setApprovals((d.pending as Approval[]) || []);
      } catch {
        /* 后端重启期间保持现状，下一轮再试 */
      }
    };
    void tick();
    const timer = window.setInterval(tick, busy ? 1200 : 4000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [id, busy]);

  async function changePermission(
    mode: PermissionPreset["mode"],
    approval: PermissionPreset["approval"],
  ) {
    try {
      const d: PermissionState = await fetch(API_URL.permissionsSave, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sessionId: id, mode, approval }),
      }).then((r) => r.json());
      setPerm((prev) => ({ ...(prev as PermissionState), ...d }));
    } catch {
      void loadPerm();
    }
  }

  async function decideApproval(
    approvalId: string,
    decision: "allow-once" | "allow-session" | "deny",
  ) {
    setApprovals((list) => list.filter((a) => a.id !== approvalId));
    try {
      await fetch(API_URL.approval(approvalId), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision }),
      });
      if (decision === "allow-session") void loadPerm();
    } catch {
      /* 超时/已被处理：下一次轮询会同步真实状态 */
    }
  }
  const empty = messages.length === 0;

  const viewportRef = useRef<HTMLDivElement>(null);
  /** 用户是否还"贴着底部"。翻历史时不打断他，回到贴底才继续自动跟随 */
  const stick = useRef(true);

  useEffect(() => {
    const el = viewportRef.current;
    if (!el) return;
    const onScroll = () => {
      stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    };
    onScroll();
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, [empty]);

  useEffect(() => {
    const el = viewportRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [messages]);

  // 公式、Mermaid、代码着色都是异步渲染的：它们渲染完会撑高内容，
  // 只在 messages 变化时滚一次会停在半路。这里盯着内容高度，贴底就继续跟随。
  useEffect(() => {
    const el = viewportRef.current;
    const inner = el?.firstElementChild;
    if (!el || !inner || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      if (stick.current) el.scrollTop = el.scrollHeight;
    });
    ro.observe(inner);
    return () => ro.disconnect();
  }, [empty]);

  function send(text?: string) {
    const t = (text ?? input).trim();
    if (!t || busy) return;
    onFirstMessage?.(t);
    sendMessage({ text: t });
    setInput("");
  }

  if (empty) {
    return (
      <div className="welcome-wrap">
        <div className="welcome-hero">
          <img className="welcome-logo" src="/c4e-logo-tight.png" alt="C4E" draggable={false} />
          <h1 className="welcome-greet">{greeting()}</h1>
          <p className="welcome-sub">C4E Agent · 本地工作区 · LangGraph 内核</p>
        </div>
        <div className="welcome-compose">
          <Composer
            value={input}
            onChange={setInput}
            onSend={() => send()}
            onStop={stop}
            busy={busy}
            model={modelNow}
            perm={perm}
            onPerm={changePermission}
            root={fileRoot}
            onModelPicked={setModelNow}
          />
          <div className="chips">
            {CHIPS.map((c) => (
              <button key={c.label} type="button" className="chip" onClick={() => send(c.prompt)}>
                {c.icon}
                <span>{c.label}</span>
              </button>
            ))}
          </div>
          <ContextBar info={context} busy={busy} onOpen={onOpenContext} />
        </div>
      </div>
    );
  }

  return (
    <>
      <div className="chat-scroll" ref={viewportRef}>
        <div className="chat-inner">
          {messages.map((m, i) => {
            // 只有最后一条助手消息能"重新生成"：重跑一条中间的会把它后面的分支丢掉
            const lastAssistant =
              m.role === "assistant" && !messages.slice(i + 1).some((x) => x.role === "assistant");
            return (
              <MessageRow
                key={m.id}
                message={m}
                onOpenFile={onOpenFile}
                specs={toolSpecs}
                onCopy={copyText}
                onRegenerate={lastAssistant && !busy ? () => { void regenerate(); } : undefined}
                onEdit={
                  m.role === "user"
                    ? () => {
                        const t = m.parts
                          .filter((p) => p.type === "text")
                          .map((p) => (p as { text: string }).text)
                          .join("\n");
                        setInput(t);
                      }
                    : undefined
                }
              />
            );
          })}
          {error && (
            <div className="chat-error">
              <span>请求中断：{error.message || "请检查后端是否已启动"}</span>
              {onResync && (
                <button
                  className="zc-btn"
                  onClick={onResync}
                  title="已跑完的部分存在服务端事件日志里，重新同步即可看到"
                >
                  同步服务端进度
                </button>
              )}
            </div>
          )}
        </div>
      </div>
      {toast && <div className="chat-toast">{toast}</div>}
      {approvals.slice(0, 1).map((a) => (
        <ApprovalDock key={a.id} item={a} onDecide={decideApproval} busy={busy} />
      ))}
      <ContextBar info={context} busy={busy} onOpen={onOpenContext} />
      <Composer
        value={input}
        onChange={setInput}
        onSend={() => send()}
        onStop={stop}
        busy={busy}
        model={modelNow}
        compact
        perm={perm}
        onPerm={changePermission}
        root={fileRoot}
        onModelPicked={setModelNow}
      />
    </>
  );
}
