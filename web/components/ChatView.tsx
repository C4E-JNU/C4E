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
// 别名：本文件已有同名局部函数（包装成 toast），两者是不同东西
import { copyText as copyTextSafe } from "./clipboard";
import { ApprovalDock, PermissionPicker } from "./Permissions";
import { MessageText } from "./zcode/MessageText";
import { Icon } from "./icons";
import { Reasoning, ReasoningContent, ReasoningTrigger } from "./zcode/ai-elements/reasoning";
import ToolCard from "./ToolCard";
import ChatOutline from "./ChatOutline";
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
  /** 草稿态（还没建会话）：欢迎页照常显示，首条消息由外层先建会话再发送 */
  draft?: boolean;
  onDraftSend?: (text: string) => void;
  /** 建会话后要自动发出的第一条消息（外层创建完会话把原文递进来） */
  initialPrompt?: string;
  onPromptConsumed?: () => void;
  /** 草稿态选权限：先记在外层，建完会话再写进会话策略（不能写到空会话上） */
  onDraftPerm?: (mode: PermissionPreset["mode"], approval: PermissionPreset["approval"]) => void;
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

/**
 * 界面显示偏好（设置页「显示思考过程 / 显示待办」）：
 * 之前是写进 localStorage 就没人读的假开关，现在真实接入渲染——
 * 设置页 patch 时广播 c4e-settings-changed，这里实时跟随。
 */
function useDisplayPrefs(): { showThought: boolean; showTodo: boolean } {
  const [prefs, setPrefs] = useState(() => {
    try {
      const raw = localStorage.getItem("c4e.settings.v1");
      const d = raw ? JSON.parse(raw) as Record<string, unknown> : {};
      return { showThought: d.showThought !== false, showTodo: d.showTodo !== false };
    } catch {
      return { showThought: true, showTodo: true };
    }
  });
  useEffect(() => {
    const h = (e: Event) => {
      const d = ((e as CustomEvent).detail || {}) as Record<string, unknown>;
      setPrefs({ showThought: d.showThought !== false, showTodo: d.showTodo !== false });
    };
    window.addEventListener("c4e-settings-changed", h);
    return () => window.removeEventListener("c4e-settings-changed", h);
  }, []);
  return prefs;
}

function AssistantParts({
  message,
  onOpenFile,
  specs,
  showThought,
  showTodo,
}: {
  message: UIMessage;
  onOpenFile?: (p: string) => void;
  specs?: ToolSpec[];
  /** 界面设置：显示思考过程 / 显示待办（真实生效，见 useDisplayPrefs） */
  showThought: boolean;
  showTodo: boolean;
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
          if (!showThought) return null; // 设置里关掉"显示思考过程"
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
          if (!showTodo && name === "todo_write") return null; // 设置里关掉"显示待办"
          return (
            <ToolCard
              key={key}
              name={name}
              spec={specs?.find((s) => s.name === name)}
              input={p.input}
              output={p.output}
              state={p.state}
              errorText={p.errorText}
              onOpenFile={onOpenFile}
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

/** 取一条消息的全部文本（编辑回填 / 复制共用） */
function messagesText(m: UIMessage): string {
  return m.parts
    .filter((p) => p.type === "text")
    .map((p) => (p as { text: string }).text)
    .join("\n");
}

/** 一条消息上的操作：都只在鼠标悬停时出现，不占版面 */
function MsgOps({
  text,
  onCopy,
  onRegenerate,
  onEdit,
  onRewind,
}: {
  text: string;
  onCopy: (t: string) => void;
  onRegenerate?: () => void;
  onEdit?: () => void;
  onRewind?: () => void;
}) {
  return (
    <div className="msg-ops">
      <button type="button" onClick={() => onCopy(text)} title="复制全文">复制</button>
      {onEdit && (
        <button type="button" onClick={onEdit} title="编辑这条消息（它之后的内容会被覆盖）">
          编辑
        </button>
      )}
      {onRewind && (
        <button
          type="button"
          onClick={onRewind}
          title="回滚到这里：之后的回复与工作区文件改动一起还原"
        >
          回滚
        </button>
      )}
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
  onRewind,
  editState,
  onEditText,
  onEditCancel,
  onEditSubmit,
  fileRoot,
  showThought,
  showTodo,
}: {
  message: UIMessage;
  onOpenFile?: (p: string) => void;
  specs?: ToolSpec[];
  onCopy: (t: string) => void;
  onRegenerate?: () => void;
  onEdit?: () => void;
  onRewind?: () => void;
  editState?: { text: string };
  onEditText?: (t: string) => void;
  onEditCancel?: () => void;
  onEditSubmit?: (t: string) => void;
  /** 分组目录：历史图片按它取 /raw，不传的话非默认分组图片 404 */
  fileRoot?: string;
  /** 界面设置透传：显示思考 / 显示待办 */
  showThought: boolean;
  showTodo: boolean;
}) {
  const full = message.parts
    .filter((p) => p.type === "text")
    .map((p) => (p as { text: string }).text)
    .join("\n");
  if (message.role === "user") {
    if (editState) {
      // ChatGPT 式内联编辑：气泡原地变成输入框，主流程点击"发送"后才弹覆盖确认
      return (
        <div className="msg user" data-mid={message.id}>
          <div className="msg-edit">
            <textarea
              autoFocus
              value={editState.text}
              rows={Math.min(10, Math.max(2, editState.text.split("\n").length + 1))}
              onChange={(e) => onEditText?.(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  if (editState.text.trim()) onEditSubmit?.(editState.text);
                } else if (e.key === "Escape") {
                  onEditCancel?.();
                }
              }}
              placeholder="编辑这条消息…（Enter 发送，Shift+Enter 换行，Esc 取消）"
            />
            <div className="msg-edit-ops">
              <span className="msg-edit-warn">发送后，这条消息之后的所有消息与产物将被移除</span>
              <button type="button" className="zc-btn" onClick={() => onEditCancel?.()}>取消</button>
              <button
                type="button"
                className="zc-btn primary"
                disabled={!editState.text.trim()}
                onClick={() => onEditSubmit?.(editState.text)}
              >
                发送
              </button>
            </div>
          </div>
        </div>
      );
    }
    const imageParts = message.parts.filter((p) => p.type === "data-image") as ImageAttachment[];
    return (
      <div className="msg user" data-mid={message.id}>
        {/* 用户气泡也要走 markdown：粘一段代码或 `**重点**` 时不该把语法原样显示出来 */}
        <div className="bubble-user">
          {imageParts.length > 0 && (
            <div className="msg-images">
              {imageParts.map((im, i) => (
                <img
                  key={`${im.data.image}-${i}`}
                  src={API_URL.raw(im.data.image, fileRoot)}
                  alt={im.data.name || "附件图片"}
                  title={im.data.name || "附件图片"}
                  onClick={() => window.open(API_URL.raw(im.data.image, fileRoot), "_blank")}
                />
              ))}
            </div>
          )}
          <MessageText text={full} onOpenFile={onOpenFile} variant="user" />
        </div>
        <MsgOps text={full} onCopy={onCopy} onEdit={onEdit} onRewind={onRewind} />
      </div>
    );
  }
  return (
    <div className="msg assistant" data-mid={message.id}>
      <div className="msg-avatar"><img src="/c4e-icon.png?v=2" alt="" /></div>
      <div className="msg-body">
        <AssistantParts
          message={message}
          onOpenFile={onOpenFile}
          specs={specs}
          showThought={showThought}
          showTodo={showTodo}
        />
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
  const [options, setOptions] = useState<{ value: string; label: string; provider_name: string; model: string }[]>([]);
  const boxRef = useRef<HTMLSpanElement>(null);
  // 不要拿一个写死的型号兜底：供应商下线旧 id 之后，兜底串会让药丸长期显示
  // 一个根本不存在的模型（用户看到 deepseek-chat 却跑着 flash）。取不到就说"默认模型"。
  const current = ((model || "").split(":").pop() || "默认模型") as string;

  useEffect(() => {
    if (!open) return;
    // 选项来自供应商配置（启用 + 已填密钥的家的全部模型），不是写死的白名单。
    // 每次打开都拉：用户可能刚在设置页加了一个模型。
    fetch(API_URL.providers, { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { picker?: { value: string; label: string; provider_name: string; model: string }[] }) => {
        setOptions(d.picker || []);
      })
      .catch(() => setOptions([]));
  }, [open]);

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
    const [provider, ...rest] = value.split(":");
    const picked = rest.join(":");
    onPicked(picked);
    try {
      // 切换供应商要服务端一起改：base_url / 密钥由后端按 provider 查
      await fetch(API_URL.providerActive, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider, model: picked }),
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
          {options.length === 0 && <div className="model-menu-empty">还没有可用模型：先到设置 → 模型设置里填密钥</div>}
          {options.map((o) => (
            <button
              key={o.value}
              className={o.model === current ? "on" : ""}
              onClick={() => pick(o.value)}
              title={`${o.provider_name} · ${o.model}`}
            >
              <span>{o.label}</span>
              <small>{o.provider_name}</small>
              {o.model === current && <Icon name="check" size={13} className="tick" />}
            </button>
          ))}
          <div className="model-menu-foot">改的是全局参数，下一轮生效</div>
        </div>
      )}
    </span>
  );
}

/** @ 引用：点按钮或在输入框敲 @ 都能打开，选一个分组里的文件插进正文。 */
function FileMention({
  root,
  onPick,
  openSignal = 0,
}: {
  root?: string;
  onPick: (path: string) => void;
  /** 输入框里敲了 @：外层自增这个数，菜单随之展开 */
  openSignal?: number;
}) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<{ path: string; name: string }[]>([]);
  const [q, setQ] = useState("");
  const boxRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (openSignal > 0) setOpen(true);
  }, [openSignal]);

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
        className={`pill at-pill${open ? " on" : ""}`}
        title="引用工作区文件（也可以直接敲 @）"
        aria-label="引用工作区文件"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <Icon name="at" size={15} />
      </button>
      {open && (
        <div className="mention-menu">
          <input
            autoFocus
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="筛选文件…（Esc 关闭）"
            onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}
          />
          <div className="mention-list">
            {shown.length === 0 && (
              <div className="empty-hint">
                {items.length === 0 ? "这个分组里还没有文件" : "没有匹配的文件"}
              </div>
            )}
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

/** AI SDK v7 的自定义 data part（同 data-subagent 的做法）：中立图片引用。
 *  不放 base64——落盘后只传工作区路径，服务端 adapter 再读盘转 provider wire。 */
type ImageAttachment = {
  type: "data-image";
  data: {
    image: string;
    mediaType: string;
    name: string;
    width?: number;
    height?: number;
  };
};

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
  const fileRef = useRef<HTMLInputElement>(null);
  /** 上传中：按钮转圈禁用，防止重复提交 */
  const [uploading, setUploading] = useState(false);
  /** 敲 @ 打开引用菜单的计数器 + 那个 @ 的位置（选中后要把它换成 @路径） */
  const [mentionTick, setMentionTick] = useState(0);
  const atPos = useRef<number | null>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [value]);

  /** 上传到工作区后把 @path 追加到输入框末尾（对照 dsh file-upload → @file 提及）。
   *  图片也走这里：所有文件统一"进工作区 + @引用"，没有独立的图片附件通道
   *  （用户特化 2026-12-01，主流 dsh 有 composer 图片附件，用户明确不要）。 */
  async function uploadFiles(files: FileList | null) {
    if (!files?.length) return;
    setUploading(true);
    try {
      for (const f of Array.from(files)) {
        const fd = new FormData();
        fd.append("file", f);
        // 图片用 /upload-image（magic bytes 验类型 + sha 去重落 .c4e/images），
        // 其它文件用 /upload（落工作区根）；两者返回的都是工作区引用，统一 @ 提及。
        const isImage = f.type.startsWith("image/");
        const r = await fetch(isImage ? API_URL.filesUploadImage(root) : API_URL.filesUpload(root),
          { method: "POST", body: fd });
        const d = (await r.json()) as { path?: string; error?: string };
        if (d.path) {
          const token = `@${d.path} `;
          const el = ref.current;
          const cur = el ? el.value : value;
          onChange(`${cur}${cur && !cur.endsWith(" ") ? " " : ""}${token}`);
        } else {
          window.alert(d.error || "上传失败");
        }
      }
    } catch {
      window.alert("上传失败：请检查后端服务");
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  function insertMention(path: string) {
    const el = ref.current;
    const token = `@${path} `;
    // 敲 @ 唤起的菜单：把那个 @ 原地替换成完整引用，不留一个孤零零的 @
    const typedAt = atPos.current;
    atPos.current = null;
    if (!el && typedAt == null) {
      onChange(`${value}${value && !value.endsWith(" ") ? " " : ""}${token}`);
      return;
    }
    const start = typedAt ?? el?.selectionStart ?? value.length;
    const end = typedAt != null ? start + 1 : (el?.selectionEnd ?? value.length);
    const next = `${value.slice(0, start)}${token}${value.slice(end)}`;
    onChange(next);
    window.requestAnimationFrame(() => {
      el?.focus();
      const pos = start + token.length;
      el?.setSelectionRange(pos, pos);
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
          onChange={(e) => {
            const next = e.target.value;
            const caret = e.target.selectionStart ?? next.length;
            // 在行首或空格后敲 @：主流编辑器都是这个触发规则，避免邮箱/装饰符误触发
            if (next.length === value.length + 1 && next[caret - 1] === "@") {
              const prev = next[caret - 2];
              if (!prev || /\s/.test(prev)) {
                atPos.current = caret - 1;
                setMentionTick((v) => v + 1);
              }
            }
            onChange(next);
          }}
          onPaste={(e) => {
            // 粘贴图片 = 上传一个文件：落工作区 + @引用，不开独立图片附件通道
            const files = e.clipboardData.files;
            if (files.length) { e.preventDefault(); void uploadFiles(files); }
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              onSend();
            }
          }}
          placeholder="向 C4E 提问，Enter 发送，Shift+Enter 换行"
        />
        <div className="composer-bar">
          <button
            type="button"
            className="icon-btn"
            title={uploading ? "上传中…" : "上传文件到工作区，Agent 用 @路径 读取"}
            onClick={() => fileRef.current?.click()}
            disabled={uploading}
          >
            <Icon name="paperclip" size={16} />
          </button>
          <input
            ref={fileRef}
            type="file"
            multiple
            hidden
            onChange={(e) => void uploadFiles(e.target.files)}
          />
          <FileMention root={root} onPick={insertMention} openSignal={mentionTick} />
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

/** 上下文页脚：让"什么时候会开始忘事"变成可见的数字，而不是突然报错。
 *
 * 两个信息密度上的选择（2026-12-01）：
 * 1. 进度条按类别分段（工具结果 / 对话文本 / 记忆 / 系统与约定）。只给一个总数，
 *    用户看到 60% 也不知道该压哪一块——工具输出堆的和历史对话太长，处理方式不同。
 * 2. 「立即压缩」放在这里而不是埋进设置页：主流 CLI 是 /compact，我们是 Web，
 *    等价物就是这个按钮，位置要贴着占用条（用户正是在看到数字时才想压）。
 */
function ContextBar({
  info, busy, onOpen, onCompact, compacting,
}: {
  info?: ContextInfo | null;
  busy: boolean;
  onOpen?: () => void;
  onCompact?: () => void;
  compacting?: boolean;
}) {
  if (!info) return null;
  const pct = Math.min(100, Math.round((info.ratio || 0) * 100));
  const k = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));
  const trigger = info.triggerTokens ? k(info.triggerTokens) : "80%";
  const b = info.breakdown;
  const segs = b
    ? [
        { cls: "seg-tools", v: b.tools, label: "工具结果" },
        { cls: "seg-text", v: b.text, label: "对话文本" },
        { cls: "seg-mem", v: b.memory, label: "记忆" },
        { cls: "seg-sys", v: b.system + (b.instructions || 0), label: "系统与约定" },
      ].filter((s) => s.v > 0)
    : [];
  const tip = [
    `到 ${trigger} tokens 触发压缩（${info.strategy || "summary"}）`,
    info.pruneTokens ? `先裁旧工具结果：${k(info.pruneTokens)}` : "",
    b ? "—— 占用构成 ——" : "",
    ...segs.map((s) => `${s.label} ${s.v}`),
    info.compacted && info.rawTokens
      ? `已压缩过：原始 ${k(info.rawTokens)} → 现在 ${k(info.tokens)}`
      : "",
    "点击打开上下文设置",
  ].filter(Boolean).join("\n");
  return (
    <div className="ctx-bar" title={tip} onClick={onOpen} role={onOpen ? "button" : undefined}>
      <span className="ctx-track">
        {segs.length ? (
          segs.map((s) => (
            <span
              key={s.cls}
              className={`ctx-seg ${s.cls}`}
              style={{ width: `${Math.min(100, (s.v / Math.max(1, info.budget)) * 100)}%` }}
            />
          ))
        ) : (
          <span className="ctx-fill" style={{ width: `${pct}%` }} />
        )}
      </span>
      <span className="ctx-num">{k(info.tokens)} / {k(info.budget)}</span>
      <span className="ctx-turn">{info.messages} 条消息</span>
      {Boolean(info.memTokens) && <span className="ctx-mem">记忆 {k(info.memTokens || 0)}</span>}
      {info.compacted && <span className="ctx-badge">已压缩</span>}
      {busy && <span className="ctx-live">生成中</span>}
      {onCompact && !busy && (
        <button
          type="button"
          className="ctx-compact"
          disabled={compacting}
          title="把较早的对话压成一条摘要，保留最近若干条；原文不删，只是模型不再看到"
          onClick={(e) => {
            e.stopPropagation();
            onCompact();
          }}
        >
          {compacting ? "压缩中…" : "压缩"}
        </button>
      )}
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
  draft,
  onDraftSend,
  initialPrompt,
  onPromptConsumed,
  onDraftPerm,
}: Props) {
  const displayPrefs = useDisplayPrefs();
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
  /** 手动压缩进行中：按钮要显示进度并禁用，避免连点发两次模型调用 */
  const [compacting, setCompacting] = useState(false);
  /** 用户刚在输入框里换的模型：先本地生效，免得等下一次 /api/status 轮询才变。
   *  useChat 挂载时 /api/status 往往还没回来，model 是 undefined；只把 prop 当
   *  初始值会让药丸永远停在"默认模型"。所以 prop 到位后跟上，但用户手动选过就不再覆盖。 */
  const [modelNow, setModelNow] = useState(model);
  const modelPicked = useRef(false);
  useEffect(() => {
    if (model && !modelPicked.current) setModelNow(model);
  }, [model]);
  const pickModel = useCallback((v: string) => {
    modelPicked.current = true;
    setModelNow(v);
  }, []);
  const [toast, setToast] = useState("");
  /** 内联编辑（ChatGPT 式）：正在改哪条用户消息、改成什么 */
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  /** 覆盖确认。编辑/重新生成的主流语义（ai@7 sendMessage/regenerate + messageId）
      是把 messageId 之后的对话全部丢弃；我们没有版本树兜底，丢弃前必须问一声
      （用户明确要求的特化：提示"会丢失之后的所有产物"）。 */
  const [confirm, setConfirm] = useState<{
    kind: "edit" | "regen" | "rewind";
    messageId: string;
    text: string;
    lostCount: number;
  } | null>(null);
  /** 消息队列：busy 时提交的话先排在这里，turn 结束自动补发 */
  const [queue, setQueue] = useState<{ id: string; text: string }[]>([]);

  const copyText = useCallback(async (t: string) => {
    // 走统一 helper：局域网 IP（非安全上下文）下 navigator.clipboard 不存在，
    // 这里要能降级，否则手机上点"复制"永远失败
    setToast(await copyTextSafe(t) ? "已复制" : "复制失败：浏览器不给剪贴板权限");
    window.setTimeout(() => setToast(""), 1600);
  }, []);

  const busy = status === "streaming" || status === "submitted";

  /** 手动压缩：主流 /compact 的 GUI 等价物。失败原因原样展示（后端给的是
   *  可读文案：还在跑 / 没历史可压 / 摘要失败），不要笼统说"压缩失败"。 */
  const doCompact = useCallback(async () => {
    if (!id || compacting) return;
    setCompacting(true);
    try {
      const r = await fetch(API_URL.compact(id), { method: "POST" });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || "压缩失败");
      const saved = Number(d.saved || 0);
      setToast(
        `已压缩 ${d.items || 0} 条，省下 ${saved >= 1000 ? `${(saved / 1000).toFixed(1)}k` : saved} tokens`
      );
      onTurnEnd?.(); // 让外层重新拉 /context 与历史
    } catch (e) {
      setToast(e instanceof Error ? e.message : "压缩失败");
    } finally {
      setCompacting(false);
      window.setTimeout(() => setToast(""), 3200);
    }
  }, [id, compacting, onTurnEnd]);

  // 排队补发：只在 busy→idle 的转折点发下一条（用 ref 记上一拍状态，避免
  // "队列里剩多条时连发"——sendMessage 的 status 变更比状态渲染慢一拍）。
  const wasBusy = useRef(false);
  useEffect(() => {
    const ended = wasBusy.current && !busy;
    wasBusy.current = busy;
    if (!ended || busy || queue.length === 0) return;
    const next = queue[0];
    setQueue((q) => (q[0]?.id === next.id ? q.slice(1) : q));
    onFirstMessage?.(next.text || "[图片]");
    sendMessage({ text: next.text });
    // 故意只依赖 busy：queue 的变化不应触发补发，只有"一轮结束"才发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [busy]);

  /** 确认框点了"覆盖并继续"：走 AI SDK 主流截断语义，服务端同步截断日志 */
  function runConfirm() {
    if (!confirm) return;
    if (confirm.kind === "edit") {
      sendMessage({ text: confirm.text, messageId: confirm.messageId });
    } else if (confirm.kind === "regen") {
      void regenerate({ messageId: confirm.messageId });
    } else {
      // 回滚（ZCode rewind 语义）：日志截断 + 内核重建 + 文件还原，服务端一把完成；
      // 完成后重挂消息列表（histVersion 会从事件日志重新派生）
      void (async () => {
        try {
          const r = await fetch(API_URL.rewind(id), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ messageId: confirm.messageId }),
          });
          const d = (await r.json()) as { error?: string; detail?: string; files?: { restored?: number; removed?: number; note?: string } };
          if (!r.ok || d.error || d.detail) {
            setToast(String(d.error || d.detail || "回滚失败"));
          } else {
            const f = d.files || {};
            setToast(
              f.note ? f.note :
              `已回滚（文件还原 ${f.restored ?? 0} 个，删除 ${f.removed ?? 0} 个）`,
            );
            onResync?.();
          }
        } catch {
          setToast("回滚失败：请检查后端服务");
        }
        window.setTimeout(() => setToast(""), 2600);
      })();
    }
    setConfirm(null);
    setEditing(null);
    if (confirm.kind === "edit") setInput("");
  }

  const loadPerm = useCallback(async () => {
    // 草稿态传空 id：后端回"全局默认"，选择器照样能用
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
    if (!id) return;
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
    if (draft) {
      // 还没有会话 id：先本地生效，建会话时由外层落到会话策略
      setPerm((prev) => (prev ? { ...prev, mode, approval, preset: "" } : prev));
      onDraftPerm?.(mode, approval);
      return;
    }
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
    if (!t) return;
    if (draft) {
      // 草稿：先把原文交给外层（它负责建会话并回填 initialPrompt），这里不发请求
      onDraftSend?.(t);
      setInput("");
      return;
    }
    if (busy) {
      // 排队语义（主流：dsh steering-history / ZCode queue.tsx / ChatGPT）：
      // 生成中再提交的消息先进队列，这一轮跑完自动按顺序发出，不打断当前回复。
      setQueue((q) => [...q, {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        text: t,
      }]);
      if (!text) setInput("");
      return;
    }
    onFirstMessage?.(t);
    // 图片不开独立附件通道（用户特化）：@工作区路径 写进文本，服务端识别
    // 图片引用后按"默认多模态"直发模型，provider 拒绝才 OCR 降级。
    sendMessage({ text: t });
    if (!text) setInput("");
  }

  // 外层建完会话把首条消息递进来：这里自动发一次（草稿 → 真实会话的交接点）。
  // ref 防重：StrictMode 会重复跑一次 effect，重复发就是两条一样的提问。
  const autoSent = useRef(false);
  useEffect(() => {
    if (!initialPrompt || autoSent.current) return;
    autoSent.current = true;
    onFirstMessage?.(initialPrompt);
    sendMessage({ text: initialPrompt });
    onPromptConsumed?.();
  }, [initialPrompt, onFirstMessage, onPromptConsumed, sendMessage]);

  if (empty) {
    return (
      <div className="welcome-wrap">
        <div className="welcome-hero">
          <img className="welcome-logo" src="/c4e-logo-tight.png?v=2" alt="C4E" draggable={false} />
          {/* 品牌区（2026-12-02 用户定）：课题组实名 + fastWork */}
          <h1 className="welcome-greet">{greeting()}</h1>
          <p className="welcome-sub">
            <span className="welcome-brand">C4EAI fastWork</span>
            <span className="welcome-org">Computing for Environment Group · Jiangnan University</span>
          </p>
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
            onModelPicked={pickModel}
          />
          <div className="chips">
            {CHIPS.map((c) => (
              <button key={c.label} type="button" className="chip" onClick={() => send(c.prompt)}>
                {c.icon}
                <span>{c.label}</span>
              </button>
            ))}
          </div>
          <ContextBar
            info={context}
            busy={busy}
            onOpen={onOpenContext}
            onCompact={id ? doCompact : undefined}
            compacting={compacting}
          />
        </div>
      </div>
    );
  }

  return (
    <>
      <div className="chat-scroll" ref={viewportRef}>
        <div className="chat-inner">
          {messages.map((m, i) => {
            // 重新生成放开到任意助手消息（主流如此）：最后一条没有后续内容，
            // 直接重跑；中间的需要先弹覆盖确认，因为它会把后面的轮次全丢掉。
            const regen = () => {
              const lostCount = messages.length - i - 1;
              if (lostCount === 0) {
                void regenerate({ messageId: m.id });
              } else {
                setConfirm({ kind: "regen", messageId: m.id, text: "", lostCount });
              }
            };
            return (
              <MessageRow
                key={m.id}
                message={m}
                onOpenFile={onOpenFile}
                specs={toolSpecs}
                fileRoot={fileRoot}
                showThought={displayPrefs.showThought}
                showTodo={displayPrefs.showTodo}
                onCopy={copyText}
                onRegenerate={m.role === "assistant" && !busy ? regen : undefined}
                onEdit={
                  m.role === "user" && !busy
                    ? () => setEditing({ id: m.id, text: messagesText(m) })
                    : undefined
                }
                onRewind={
                  m.role === "user" && !busy
                    ? () =>
                        setConfirm({
                          kind: "rewind",
                          messageId: m.id,
                          text: "",
                          lostCount: messages.length - i - 1,
                        })
                    : undefined
                }
                editState={editing?.id === m.id ? { text: editing.text } : undefined}
                onEditText={(t) =>
                  setEditing((e) => (e && e.id === m.id ? { id: e.id, text: t } : e))
                }
                onEditCancel={() => setEditing(null)}
                onEditSubmit={(t) =>
                  setConfirm({
                    kind: "edit",
                    messageId: m.id,
                    text: t,
                    lostCount: messages.length - i - 1,
                  })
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
      <ChatOutline
        messages={messages}
        viewportRef={viewportRef}
        onJump={() => { stick.current = false; }}
      />
      {confirm && (
        <div className="modal-mask" onClick={() => setConfirm(null)}>
          <div
            className="modal-card confirm-card"
            role="dialog"
            aria-label="覆盖警告"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="modal-head">
              <div>
                <b>覆盖警告</b>
                <small>此操作不可恢复</small>
              </div>
              <button className="icon-btn" onClick={() => setConfirm(null)} title="取消">×</button>
            </div>
            <div className="modal-body confirm-body">
              {confirm.kind === "rewind" ? (
                <>
                  <p>
                    回滚到这条消息：之后的 <b>{confirm.lostCount} 条消息</b>和对应产物记录会被移除，
                    <b>工作区文件会还原到这条消息发出前的状态</b>。
                  </p>
                  <p className="confirm-dim">
                    这条消息本身会保留，你可以编辑后重发或直接重试。此操作不可恢复。
                  </p>
                </>
              ) : (
                <>
                  <p>
                    {confirm.kind === "edit" ? "编辑这条消息" : "重新生成这条回复"}会把它之后的
                    <b> {confirm.lostCount} 条消息</b>全部从对话中移除，
                    包括工具调用记录、子智能体报告等产物。
                  </p>
                  <p className="confirm-dim">
                    已写入工作区的文件不会被删除，但对话里将看不到对应的记录，也没有版本历史可回退。
                  </p>
                </>
              )}
            </div>
            <div className="modal-foot">
              <button className="zc-btn" onClick={() => setConfirm(null)}>取消</button>
              <button className="zc-btn danger-solid" onClick={runConfirm}>覆盖并继续</button>
            </div>
          </div>
        </div>
      )}
      {toast && <div className="chat-toast">{toast}</div>}
      {queue.length > 0 && (
        <div className="msg-queue" role="list" aria-label="排队消息">
          <div className="msg-queue-cap">排队中 · 当前回复结束后自动发送</div>
          {queue.map((q) => (
            <div key={q.id} className="msg-queue-item" role="listitem">
              <span className="msg-queue-txt">{q.text}</span>
              <button
                type="button"
                className="icon-btn"
                title="移出队列"
                onClick={() => setQueue((list) => list.filter((x) => x.id !== q.id))}
              >
                <Icon name="close" size={13} />
              </button>
            </div>
          ))}
        </div>
      )}
      {approvals.slice(0, 1).map((a) => (
        <ApprovalDock key={a.id} item={a} onDecide={decideApproval} busy={busy} />
      ))}
      <ContextBar
            info={context}
            busy={busy}
            onOpen={onOpenContext}
            onCompact={id ? doCompact : undefined}
            compacting={compacting}
          />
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
        onModelPicked={pickModel}
      />
    </>
  );
}
