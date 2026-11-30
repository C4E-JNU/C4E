"use client";

/**
 * 侧栏内嵌的三层记忆快速面板（2026-12-01 用户特化要求）：
 * 用户原话"三层记忆的功能直接在侧边栏，方便快速编辑和阅读"。
 *
 * 主流对照：Claude Code 用 /memory 命令一键打开记忆文件；WorkBuddy 的记忆在
 * 设置页里。用户要求比主流更进一步——记忆面板常驻侧栏入口，一次点击直接编辑，
 * 所以这是明确的用户特化；完整功能（注入开关/自动摘要/层删除）仍在设置页。
 *
 * 数据跟随当前任务：组内记忆取当前任务的分组，会话记忆取当前任务；
 * 没有活动任务时组内/会话两层只读提示。
 */

import { useCallback, useEffect, useState } from "react";
import { API_URL } from "./api";
import type { MemoryData, MemoryLayer } from "./api";
import { Icon } from "./icons";

type Scope = MemoryLayer["scope"];

const TABS: { id: Scope; label: string }[] = [
  { id: "global", label: "全局" },
  { id: "group", label: "组内" },
  { id: "session", label: "会话" },
];

type Props = {
  activeId: string;
  /** 当前任务的分组 id；组内/会话两层依赖它 */
  groupId?: string | null;
  onOpenSettings: () => void;
  onToast: (msg: string) => void;
};

export default function MemoryQuick({ activeId, groupId, onOpenSettings, onToast }: Props) {
  const [scope, setScope] = useState<Scope>("global");
  const [data, setData] = useState<MemoryData | null>(null);
  const [draft, setDraft] = useState("");
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);

  const layerOf = (sc: Scope) => data?.layers?.find((l) => l.scope === sc);

  const load = useCallback(async () => {
    try {
      const d = await fetch(API_URL.memory(activeId || undefined, groupId || undefined), {
        cache: "no-store",
      }).then((r) => r.json());
      setData(d as MemoryData);
      const l = (d as MemoryData).layers?.find((x) => x.scope === scope);
      setDraft(l?.text ?? "");
      setDirty(false);
    } catch {
      setData(null);
    }
  }, [activeId, groupId, scope]);

  useEffect(() => { void load(); }, [load]);

  function pick(sc: Scope) {
    setScope(sc);
    const l = data?.layers?.find((x) => x.scope === sc);
    setDraft(l?.text ?? "");
    setDirty(false);
  }

  async function save() {
    setBusy(true);
    try {
      const ref = layerOf(scope)?.ref || "";
      const res = await fetch(API_URL.memorySave, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scope, ref, content: draft }),
      });
      if (!res.ok) throw new Error(await res.text());
      onToast(scope === "global" ? "全局记忆已保存" : scope === "group" ? "组内记忆已保存" : "会话记忆已保存");
      await load();
    } catch (e) {
      onToast(`保存失败：${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  const layer = layerOf(scope);
  const disabledReason =
    scope === "group" && !groupId ? "当前任务没有分组"
    : scope === "session" && !activeId ? "没有活动任务"
    : "";

  return (
    <div className="mem-quick" data-testid="memory-quick">
      <div className="mq-tabs">
        {TABS.map((t) => (
          <button
            key={t.id}
            className={`mq-tab${scope === t.id ? " on" : ""}`}
            onClick={() => pick(t.id)}
            title={
              t.id === "global" ? "跨所有任务共享"
              : t.id === "group" ? (data?.group ? `分组「${data.group.name}」内共享` : "当前任务没有分组")
              : (data?.session ? `仅「${data.session.title}」` : "没有活动任务")
            }
          >
            {t.label}
          </button>
        ))}
        <span className="spacer" />
        <button className="mq-more" title="在设置中编辑完整记忆（注入开关/自动摘要/删除）" onClick={onOpenSettings}>
          <Icon name="sliders" size={12} />
        </button>
      </div>

      {disabledReason ? (
        <div className="mq-empty">{disabledReason}，切到全局记忆可编辑。</div>
      ) : (
        <>
          <textarea
            className="mq-editor"
            value={draft}
            rows={6}
            onChange={(e) => { setDraft(e.target.value); setDirty(true); }}
            placeholder={
              scope === "global" ? "全局记忆：跨任务长期有效的偏好与事实"
              : scope === "group" ? "组内记忆：写入分组目录 .c4e/MEMORY.md，每轮自动注入"
              : "会话记忆：只对当前任务生效"
            }
          />
          <div className="mq-foot">
            <span className="mq-stat" title={layer?.path || undefined}>
              {layer ? `${layer.tokens} tok${layer.exists ? "" : " · 新建"}` : "—"}
            </span>
            <button
              className="mq-save"
              onClick={save}
              disabled={busy || (!dirty && !!layer?.exists)}
            >
              {busy ? "保存中…" : dirty ? "保存" : "已保存"}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
