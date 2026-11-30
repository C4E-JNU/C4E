"use client";

/**
 * 设置页 · 子智能体（自定义 agent profile）。
 *
 * 主流核对：ZCode 的 `packages/services/src/subagents/*` 把子代理定义成
 * `agents/*.md`（frontmatter: name/description/tools/model/maxTurns/color +
 * 正文系统提示词），设置里能新建、改、删、看文件路径；Claude Code 的
 * `.claude/agents` 同构。这里照同一份 schema 做表单——表单只是写文件的
 * 一种方式，文件才是唯一真相，用户随时可以用编辑器直接改。
 *
 * 只放真正会生效的字段：改完保存后内核按指纹重建，task 工具的"可选代理"
 * 说明会立刻更新；模型/工具/步数/提示词在下一轮派活时生效。
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { API_URL } from "./api";
import type { AgentProfile, AgentsState, ToolSpec } from "./api";
import { Icon } from "./icons";

type Draft = {
  previousName?: string;
  /** 从内置项"自定义"进来：还没落文件，标题要写清是给谁做覆盖 */
  fromBuiltin?: boolean;
  name: string;
  description: string;
  prompt: string;
  tools: "*" | string[];
  /** tools 为 "*" 时才有效：从全部工具里剔除这几个（ZCode 的 disallowedTools） */
  disallowedTools: string[];
  model: string;
  maxTurns: number;
  color: string;
  scope: "user" | "project";
};

const EMPTY: Draft = {
  name: "",
  description: "",
  prompt: "",
  tools: "*",
  disallowedTools: [],
  model: "",
  maxTurns: 100,
  color: "blue",
  scope: "user",
};

const SCOPE_LABEL: Record<AgentProfile["scope"], string> = {
  builtin: "内置",
  user: "全局",
  project: "当前分组",
};

export default function AgentsSection({
  groupId,
  groupName,
  onToast,
}: {
  groupId?: string;
  groupName?: string;
  onToast: (msg: string) => void;
}) {
  const [state, setState] = useState<AgentsState | null>(null);
  const [tools, setTools] = useState<ToolSpec[]>([]);
  const [models, setModels] = useState<[string, string][]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const load = useCallback(async () => {
    try {
      const d = await fetch(API_URL.agents(groupId), { cache: "no-store" }).then((r) => r.json());
      setState(d as AgentsState);
    } catch {
      setState(null);
    }
  }, [groupId]);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    fetch(API_URL.tools, { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { tools?: ToolSpec[] }) => setTools(d.tools || []))
      .catch(() => setTools([]));
    fetch(API_URL.settingsSchema, { cache: "no-store" })
      .then((r) => r.json())
      .then((d: { schema?: { key: string; options?: [string, string][] }[] }) => {
        const item = (d.schema || []).find((i) => i.key === "model.name");
        setModels(item?.options || []);
      })
      .catch(() => setModels([]));
  }, []);

  const agents = state?.agents || [];

  // 三个工具永远不给子代理（task 防递归、计划模式是主对话与用户的约定），
  // 列出来只会让用户勾了个不生效的东西——所以直接不出现在清单里。
  const NEVER = ["task", "enter_plan_mode", "exit_plan_mode"];
  const toolNames = useMemo(
    () => tools.map((t) => t.name).filter((n) => !NEVER.includes(n)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [tools],
  );

  function edit(a: AgentProfile) {
    setErr("");
    // 内置项：同名的自定义文件就是"覆盖"，所以编辑器里预填内置内容、作用域选全局
    setDraft({
      previousName: a.builtin ? undefined : a.name,
      fromBuiltin: a.builtin,
      name: a.name,
      description: a.description,
      prompt: a.prompt,
      tools: a.tools,
      disallowedTools: a.disallowedTools || [],
      model: a.model,
      maxTurns: a.maxTurns,
      color: a.color,
      scope: a.scope === "project" ? "project" : "user",
    });
  }

  async function save() {
    if (!draft) return;
    setBusy(true);
    setErr("");
    try {
      const body = { ...draft, groupId: draft.scope === "project" ? groupId : undefined };
      const url = draft.previousName
        ? API_URL.agent(draft.previousName)
        : API_URL.agents();
      const r = await fetch(url, {
        method: draft.previousName ? "PUT" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const d = await r.json();
      if (!r.ok) {
        setErr(d.detail || d.error || "保存失败");
        return;
      }
      setDraft(null);
      await load();
      onToast(`已保存子智能体「${d.agent?.name || draft.name}」`);
    } catch (e) {
      setErr(`保存失败：${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  async function remove(a: AgentProfile) {
    if (a.builtin || a.scope === "builtin") return;
    const ok = window.confirm(
      `删除子智能体「${a.name}」？\n\n只会删掉定义文件：${a.path}\n已有的对话记录不受影响。`,
    );
    if (!ok) return;
    try {
      const q = new URLSearchParams({ scope: a.scope });
      if (a.scope === "project" && groupId) q.set("groupId", groupId);
      const r = await fetch(`${API_URL.agent(a.name)}?${q}`, { method: "DELETE" });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        onToast(d.detail || "删除失败");
        return;
      }
      await load();
      onToast("已删除");
    } catch (e) {
      onToast(`删除失败：${(e as Error).message}`);
    }
  }

  if (draft) {
    const allTools = draft.tools === "*";
    return (
      <div className="ag-editor">
        <div className="ag-ed-head">
          <button className="ag-back" onClick={() => setDraft(null)}>
            <Icon name="chevronRight" size={12} className="flip-x" />
            返回列表
          </button>
          <span className="ag-ed-title">
            {draft.previousName
              ? `编辑「${draft.previousName}」`
              : draft.fromBuiltin
                ? `自定义「${draft.name}」`
                : "新建子智能体"}
          </span>
        </div>

        <div className="ag-field">
          <label>名称</label>
          <input
            value={draft.name}
            placeholder="reviewer"
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
          />
          <small>小写字母、数字、连字符；它就是模型调用时传的 subagent_type，也是文件名。</small>
        </div>

        <div className="ag-field">
          <label>描述</label>
          <input
            value={draft.description}
            placeholder="负责代码审查：只看不改，输出问题清单"
            onChange={(e) => setDraft({ ...draft, description: e.target.value })}
          />
          <small>模型靠这句话判断什么时候把活派给它，写清"擅长什么"。</small>
        </div>

        <div className="ag-field">
          <label>系统提示词</label>
          <textarea
            rows={6}
            value={draft.prompt}
            placeholder="你是代码审查员。逐条列出问题、影响与修改建议；不要直接改文件。"
            onChange={(e) => setDraft({ ...draft, prompt: e.target.value })}
          />
          <small>它会成为这个子智能体的角色设定；留空则只保留通用的"只回报告"约束。</small>
        </div>

        <div className="ag-row2">
          <div className="ag-field">
            <label>模型</label>
            <select value={draft.model} onChange={(e) => setDraft({ ...draft, model: e.target.value })}>
              <option value="">继承主模型</option>
              {models.map(([v, label]) => (
                <option key={v} value={v}>{label}</option>
              ))}
            </select>
          </div>
          <div className="ag-field">
            <label>最大步数</label>
            <input
              type="number"
              min={1}
              max={300}
              value={draft.maxTurns}
              onChange={(e) => setDraft({ ...draft, maxTurns: Number(e.target.value) || 1 })}
            />
            <small>一次派活最多走多少步（思考 + 调工具），到顶就交报告。</small>
          </div>
        </div>

        <div className="ag-field">
          <label>工具</label>
          <div className="ag-tools-head">
            <button
              className={`ag-switch${allTools ? " on" : ""}`}
              onClick={() => setDraft({ ...draft, tools: allTools ? [] : "*" })}
            >
              <span className="ag-knob" />
            </button>
            <span>{allTools ? "全部工具（含 MCP）" : `只给勾选的 ${draft.tools.length} 个`}</span>
          </div>
          {/* 全量模式下也能"排除若干"（ZCode 的 disallowedTools）：勾选状态的含义
              随开关翻转——开关关着是"只给勾选的"，开着是"从全部里排除勾选的"，
              所以标签必须写清楚，不然用户会反向理解。 */}
          <small className="ag-tools-cap">
            {allTools ? "排除（留空 = 全部给）" : "允许使用的工具"}
          </small>
          <div className="ag-tools">
            {toolNames.map((n) => {
              const spec = tools.find((t) => t.name === n);
              const on = allTools
                ? draft.disallowedTools.includes(n)
                : (draft.tools as string[]).includes(n);
              return (
                <label
                  key={n}
                  className={`ag-tool${on ? (allTools ? " off" : " on") : ""}`}
                  title={spec?.description}
                >
                  <input
                    type="checkbox"
                    checked={on}
                    onChange={(e) => {
                      if (allTools) {
                        const cur = draft.disallowedTools;
                        setDraft({
                          ...draft,
                          disallowedTools: e.target.checked ? [...cur, n] : cur.filter((x) => x !== n),
                        });
                        return;
                      }
                      const cur = draft.tools as string[];
                      setDraft({
                        ...draft,
                        tools: e.target.checked ? [...cur, n] : cur.filter((x) => x !== n),
                      });
                    }}
                  />
                  {/* MCP 工具名字是 mcp__<server>__<tool>，只显示末段会分不清来源，
                      两条服务器各有个 echo 就傻眼了 → 显示 "服务器/方法" */}
                  <span title={`${n}${spec?.hint ? ` · ${spec.hint}` : ""}`}>
                    {n.startsWith("mcp__")
                      ? `${n.split("__")[1]}/${spec?.label || n.split("__")[2]}`
                      : spec?.label || n}
                  </span>
                </label>
              );
            })}
          </div>
          <small>task / 计划模式工具永远不给子代理（防递归，和 Claude Code 同规则），所以不在清单里。</small>
        </div>

        <div className="ag-row2">
          <div className="ag-field">
            <label>颜色</label>
            <div className="ag-colors">
              {(state?.colors || ["blue"]).map((c) => (
                <button
                  key={c}
                  className={`ag-color c-${c}${draft.color === c ? " on" : ""}`}
                  onClick={() => setDraft({ ...draft, color: c })}
                  title={c}
                  aria-label={c}
                />
              ))}
            </div>
            <small>只影响卡片上的标记，方便在一轮里区分多个子代理。</small>
          </div>
          <div className="ag-field">
            <label>作用域</label>
            <div className="ag-scope">
              <button
                className={draft.scope === "user" ? "on" : ""}
                onClick={() => setDraft({ ...draft, scope: "user" })}
              >
                全局
              </button>
              <button
                className={draft.scope === "project" ? "on" : ""}
                onClick={() => setDraft({ ...draft, scope: "project" })}
                disabled={!groupId}
                title={groupId ? `只在「${groupName || "当前分组"}」里出现` : "当前没有分组"}
              >
                当前分组
              </button>
            </div>
            <small>
              {draft.scope === "project"
                ? `写到分组目录 .c4e/agents，同名时覆盖全局定义。`
                : `写到 ${state?.dirs.user || "data/agents"}，所有任务都能用。`}
            </small>
          </div>
        </div>

        {err && <div className="ag-error">{err}</div>}

        <div className="ag-actions">
          <button className="zc-btn primary" onClick={save} disabled={busy || !draft.name.trim() || !draft.description.trim()}>
            {busy ? "保存中…" : "保存"}
          </button>
          <button className="zc-btn" onClick={() => setDraft(null)}>取消</button>
          <span className="ag-hint">保存后下一轮生效：task 工具的可选代理会重新生成。</span>
        </div>
      </div>
    );
  }

  return (
    <div className="ag-list-wrap">
      <div className="ag-list">
        {!state && <div className="zc-empty">读取中…</div>}
        {agents.map((a) => (
          <div className="ag-row" key={`${a.scope}-${a.name}`}>
            <span className={`ag-dot c-${a.color}`} />
            <div className="ag-main">
              <div className="ag-name">
                {a.name}
                <span className={`ag-badge ${a.scope}`}>{SCOPE_LABEL[a.scope]}</span>
                {a.builtin && a.overrides && <span className="ag-badge user">已自定义</span>}
              </div>
              <div className="ag-desc" title={a.description}>{a.description}</div>
              <div className="ag-meta">
                <span>{a.tools === "*" ? "全部工具" : `${a.tools.length} 个工具`}</span>
                <span>·</span>
                <span>{a.model || "继承模型"}</span>
                <span>·</span>
                <span>{a.maxTurns} 步</span>
                {a.path && (
                  <>
                    <span>·</span>
                    <span className="ag-path" title={a.path}>{a.path}</span>
                  </>
                )}
              </div>
            </div>
            <div className="ag-ops">
              <button className="zc-btn" onClick={() => edit(a)}>
                {a.builtin ? "自定义" : "编辑"}
              </button>
              {!a.builtin && (
                <button className="zc-btn danger" onClick={() => remove(a)}>删除</button>
              )}
            </div>
          </div>
        ))}
      </div>

      <div className="ag-foot">
        <button className="zc-btn primary" onClick={() => { setErr(""); setDraft({ ...EMPTY, color: state?.colors?.[0] || "blue" }); }}>
          ＋ 新建子智能体
        </button>
        <span className="ag-hint">
          定义就是 markdown + frontmatter（同 ZCode 的 agent profile），可以直接用编辑器改文件。
        </span>
      </div>
    </div>
  );
}
