"use client";

/**
 * 子智能体面板：`task` 工具执行期间的实时轨迹 + 最终报告。
 *
 * 主流核对：Claude Code / WorkBuddy 的 Task 卡片都是这个形态——
 * 一张可展开的卡，头部是任务描述与状态，展开后是子代理的动作序列
 * （调了什么工具、拿到了什么结果），底部是带回主对话的报告。
 *
 * 数据来源是 AI SDK 的自定义 data part（data-subagent）：后端在 task 工具
 * 执行期间按同一 id 反复发全量快照，这里拿到的永远是最新一份，不做增量合并。
 * 刷新后由事件日志重建同结构的 part，面板因此天然持久化。
 */
import { useState } from "react";
import { Icon } from "./icons";
import { MessageText } from "./zcode/MessageText";

export type SubagentStep = {
  kind: "tool" | "text";
  name?: string;
  brief?: string;
  result?: string;
  ok?: boolean;
  text?: string;
  at?: number;
};

export type SubagentData = {
  status: "running" | "done" | "error";
  type?: string;
  desc?: string;
  steps?: SubagentStep[];
  report?: string;
  error?: string;
  elapsedMs?: number;
};

const TYPE_LABEL: Record<string, string> = {
  "general-purpose": "全能",
  explore: "只读",
};

export function SubagentPanel({ data }: { data: SubagentData }) {
  const running = data.status === "running";
  // 运行中默认展开：面板的价值就在于"正在看它干活"；跑完默认收起，让报告说话
  const [open, setOpen] = useState(running);
  const steps = data.steps || [];
  const toolCount = steps.filter((s) => s.kind === "tool").length;
  const label = TYPE_LABEL[data.type || ""] || data.type || "子智能体";

  return (
    <div className={`sa-panel${running ? " sa-running" : ""}${data.status === "error" ? " sa-error" : ""}`}>
      <button
        type="button"
        className="tc-head sa-head"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
      >
        <span className="tc-ico" data-intent="agent"><Icon name="layers" size={13} /></span>
        <span className="tc-label">子智能体 · {label}</span>
        {data.desc && <span className="tc-sum">{data.desc.slice(0, 60)}</span>}
        <span className="sa-meta">
          {toolCount > 0 && `${toolCount} 次工具调用`}
          {data.elapsedMs ? ` · ${(data.elapsedMs / 1000).toFixed(1)}s` : ""}
        </span>
        <span className="tc-state">
          {running ? <span className="tc-dot run" title="运行中" /> :
            data.status === "error" ? <span className="tc-dot err" title="失败" /> :
              <span className="tc-dot ok" title="完成" />}
        </span>
        <Icon name="chevronRight" size={12} className={`tc-chev${open ? " open" : ""}`} />
      </button>

      {open && (
        <div className="tc-body sa-body">
          {steps.map((st, i) =>
            st.kind === "tool" ? (
              <div key={i} className="sa-step">
                <span className="sa-step-ico"><Icon name="terminal" size={11} /></span>
                <span className="sa-step-name">{st.name}</span>
                {st.brief && <span className="sa-step-brief">{st.brief}</span>}
                {st.result && (
                  <span className={`sa-step-result${st.ok === false ? " bad" : ""}`} title={st.result}>
                    {st.result}
                  </span>
                )}
              </div>
            ) : (
              <div key={i} className="sa-note">{st.text}</div>
            ),
          )}
          {running && steps.length === 0 && (
            <div className="sa-note dim">子智能体正在理解任务…</div>
          )}
          {running && steps.length > 0 && <div className="sa-note dim">继续执行中…</div>}
          {data.status === "error" && data.error && (
            <div className="sa-note bad">执行失败：{data.error}</div>
          )}
          {!running && data.report && (
            <div className="sa-report">
              <div className="sa-report-cap">带回主对话的报告</div>
              <MessageText text={data.report} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
