"use client";
/**
 * 图谱库视图：力导向画布 + 右侧详情卡 + 待审队列。
 *
 * 形态对照 Obsidian graph view / llm_wiki 的 Knowledge Graph 页：
 * - 节点大小按连接数（degree），分类按颜色区分（不止靠颜色，卡片里还有文字）；
 * - 点文档节点 → 右侧滑出摘要卡（摘要 / 关键词 / 状态），可看全文、可删可重试；
 * - 待审队列（llm_wiki 的 Review 队列同职能）：低置信边与新分类提议攒在这里，
 *   批准/驳回一键处置，污染进不了主图。
 * - 渲染用 force-graph（vasturiano，npm 主流力导向库），动态 import 避免 SSR 触窗。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { API_URL_DG as API_URL } from "./api";
import { Icon } from "./icons";

type GDoc = {
  id: string; title: string; summary: string; keywords: string;
  status: string; error: string; degree: number; updated_at: number;
};
type GNode = { id: string; name: string; kind: string; degree: number };
type GEdge = { id: string; src: string; dst: string; kind: string; weight: number; origin: string };
type GView = {
  docs: GDoc[]; nodes: GNode[]; edges: GEdge[];
  stats: { docs: number; nodes: number; edges: number };
  pendingCount: number;
};
type PendingItem = {
  id: string; kind: "edge" | "node"; reason: string;
  data: Record<string, unknown>;
};

const KIND_COLOR: Record<string, string> = {
  doc: "--viz-series-1",      // 蓝：文档
  category: "--viz-series-2", // 青：分类
  project: "--viz-series-4",  // 紫：项目
  person: "--viz-series-5",   // 粉：人物
  topic: "--viz-series-6",    // 琥珀：主题
};

function cssVar(name: string): string {
  if (typeof window === "undefined") return "#888";
  const probe = document.createElement("span");
  probe.style.color = `var(${name})`;
  probe.style.display = "none";
  document.body.appendChild(probe);
  const v = getComputedStyle(probe).color;
  probe.remove();
  return v;
}

export default function GraphView({ open, onClose, onToast }: {
  open: boolean;
  onClose: () => void;
  onToast?: (msg: string) => void;
}) {
  const [view, setView] = useState<GView | null>(null);
  const [tab, setTab] = useState<"info" | "pending">("info");
  const [pending, setPending] = useState<PendingItem[]>([]);
  const [sel, setSel] = useState<{ type: "doc" | "node"; id: string } | null>(null);
  const [docFull, setDocFull] = useState<Record<string, unknown> | null>(null);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const fgRef = useRef<{ destroy?: () => void } | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [v, p] = await Promise.all([
        fetch(API_URL.root).then((r) => r.json()),
        fetch(API_URL.pending).then((r) => r.json()),
      ]);
      setView(v);
      setPending(p.items || []);
    } catch {
      onToast?.("图谱库加载失败");
    }
  }, [onToast]);

  useEffect(() => {
    if (open) void refresh();
  }, [open, refresh]);

  // 画布：open 且有数据时才建。动态 import，随主题重取颜色。
  useEffect(() => {
    if (!open || !view || !boxRef.current) return;
    let dead = false;
    (async () => {
      try {
        // force-graph 用 UMD 而不是 npm 动态 import：其 ESM 构建经 webpack 打包后
        // 工厂调用不落 DOM（实测 FG()(el) 返回对象但 canvas 不创建），UMD 同调用
        // 立即建 canvas。产物随 public/vendor 分发，加载后挂 window.ForceGraph。
        if (!(window as unknown as Record<string, unknown>).ForceGraph) {
          await new Promise<void>((resolve, reject) => {
            const s = document.createElement("script");
            s.src = "/vendor/force-graph.min.js";
            s.onload = () => resolve();
            s.onerror = () => reject(new Error("force-graph 脚本加载失败"));
            document.head.appendChild(s);
          });
        }
        const FG = (window as unknown as Record<string, unknown>).ForceGraph as
          (el: HTMLElement) => FGInstance;
        if (dead || !boxRef.current || typeof FG !== "function") return;
      fgRef.current?.destroy?.();
      boxRef.current.innerHTML = "";
      // force-graph 的实例方法全部链式返回自身，这里只声明用到的最小面
      type FGInstance = {
        destroy?: () => void;
        backgroundColor: (c: string) => FGInstance;
        nodeColor: (f: (n: { id: string }) => string) => FGInstance;
        nodeVal: (f: (n: { id: string }) => number) => FGInstance;
        nodeLabel: (f: (n: { id: string }) => string) => FGInstance;
        linkColor: (f: (l: { kind: string }) => string) => FGInstance;
        linkWidth: (f: (l: { kind: string }) => number) => FGInstance;
        linkDirectionalParticles: (f: (l: { kind: string }) => number) => FGInstance;
        linkDirectionalParticleWidth: (n: number) => FGInstance;
        graphData: (d: { nodes: unknown[]; links: unknown[] }) => FGInstance;
        onNodeClick: (f: (n: { id: string }) => void) => FGInstance;
        d3AlphaDecay: (v: number) => FGInstance;
        d3VelocityDecay: (v: number) => FGInstance;
        d3Force: (name: string) => { strength: (v: number) => void } | undefined;
        zoomToFit: (ms?: number, px?: number) => void;
      };
      // kapsule 两段式调用：FG() 返回待初始化函数，传入容器才真正建 canvas
      const fg = (FG as unknown as () => (el: HTMLElement) => FGInstance)()(
        boxRef.current);
      const docs = view.docs.map((d) => ({ ...d, _t: "doc" as const }));
      const nodes = view.nodes.map((n) => ({ ...n, _t: "node" as const }));
      const all = [...docs, ...nodes];
      const byId = new Map(all.map((x) => [x.id, x]));
      const colorOf = (x: (typeof all)[number]) => {
        if (x._t === "doc") return cssVar(KIND_COLOR.doc);
        return cssVar(KIND_COLOR[(x as GNode).kind] || KIND_COLOR.topic);
      };
      fg.backgroundColor("rgba(0,0,0,0)")
        .nodeColor((n: { id: string }) => colorOf(byId.get(n.id) || docs[0]))
        .nodeVal((n: { id: string }) => Math.max(1, byId.get(n.id)?.degree || 1) * 2)
        .nodeLabel((n: { id: string }) =>
          byId.get(n.id) ? String((byId.get(n.id) as GDoc).title ?? (byId.get(n.id) as GNode).name) : n.id)
        .linkColor((l: { kind: string }) =>
          l.kind === "belongs_to" ? cssVar("--viz-series-2") : cssVar("--viz-series-9"))
        .linkWidth((l: { kind: string }) => (l.kind === "belongs_to" ? 1.5 : 0.7))
        .linkDirectionalParticles((l: { kind: string }) => (l.kind === "belongs_to" ? 2 : 0))
        .linkDirectionalParticleWidth(1.5)
        .graphData({
          nodes: all.map((x) => ({ id: x.id })),
          links: view.edges.map((e) => ({ source: e.src, target: e.dst, kind: e.kind })),
        })
        .onNodeClick((n: { id: string }) => {
          const t = byId.get(n.id);
          if (!t) return;
          setSel({ type: t._t === "doc" ? "doc" : "node", id: n.id });
          setDocFull(null);
          setTab("info");
        })
        .d3AlphaDecay(0.05)
        .d3VelocityDecay(0.25);
      console.log("[GraphView] graphData set, nodes:", all.length, "links:", view.edges.length);
      fg.d3Force("charge")?.strength(-160);
      fgRef.current = fg;
      setTimeout(() => fg.zoomToFit(600, 60), 1400);
      } catch (e) {
        console.error("[GraphView] 画布初始化失败:", e);
      }
    })();
    return () => {
      dead = true;
      fgRef.current?.destroy?.();
      fgRef.current = null;
    };
  }, [open, view]);

  // 选中文档时拉全文（含正文）
  useEffect(() => {
    if (!sel || sel.type !== "doc") return;
    fetch(API_URL.doc(sel.id))
      .then((r) => r.json())
      .then(setDocFull)
      .catch(() => {});
  }, [sel]);

  async function post(url: string, body: Record<string, unknown>, okMsg: string) {
    setBusy(true);
    try {
      const r = await fetch(url, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "失败");
      onToast?.(okMsg);
      setSel(null);
      await refresh();
    } catch (e) {
      onToast?.(`操作失败：${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
    }
  }

  async function upload(files: FileList | null) {
    if (!files?.length) return;
    setBusy(true);
    try {
      for (const f of Array.from(files)) {
        const fd = new FormData();
        fd.append("file", f);
        const r = await fetch(API_URL.upload, { method: "POST", body: fd });
        if (!r.ok) throw new Error(`${f.name}: ${(await r.json().catch(() => ({}))).detail || "失败"}`);
      }
      onToast?.("已上传，后台解析织边中");
      await refresh();
    } catch (e) {
      onToast?.(`上传失败：${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
    }
  }

  async function doSearch() {
    if (!query.trim()) return;
    try {
      const r = await fetch(API_URL.search(query))
        .then((x) => x.json());
      const hits: { id: string; title: string; relevance: string }[] = r.results || [];
      if (!hits.length) return onToast?.("没有命中");
      setSel({ type: "doc", id: hits[0].id });
      setTab("info");
      onToast?.(`命中 ${hits.length} 条，第一条：${hits[0].title}（${hits[0].relevance}）`);
    } catch {
      onToast?.("搜索失败");
    }
  }

  if (!open) return null;
  const selDoc = sel?.type === "doc" ? (docFull || view?.docs.find((d) => d.id === sel.id)) : null;
  const selNode = sel?.type === "node" ? view?.nodes.find((n) => n.id === sel.id) : null;

  return (
    <div className="dg-root" role="dialog" aria-label="图谱库">
      <div className="dg-toolbar">
        <button className="dg-close" onClick={onClose} title="关闭">
          <Icon name="chevronDown" size={14} />
        </button>
        <b>图谱库</b>
        <span className="dg-stats">
          {view ? `${view.stats.docs} 文档 · ${view.stats.nodes} 词表节点 · ${view.stats.edges} 边` : "加载中…"}
        </span>
        <div className="dg-search">
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && doSearch()}
            placeholder="语义检索（向量 + 关键词混合）"
          />
        </div>
        <label className="pv-btn dg-upload">
          <Icon name="paperclip" size={13} />
          上传文档
          <input
            type="file"
            multiple
            hidden
            accept=".txt,.md,.pdf,.docx,.csv,.json,.py,.ts,.js,.html,.png,.jpg,.jpeg,.webp,.gif"
            onChange={(e) => void upload(e.target.files)}
          />
        </label>
        <button className="pv-btn" onClick={() => void refresh()} disabled={busy}>刷新</button>
      </div>

      <div className="dg-body">
        <div className="dg-canvas" ref={boxRef} />

        <div className="dg-side">
          <div className="dg-tabs">
            <button className={tab === "info" ? "on" : ""} onClick={() => setTab("info")}>
              详情
            </button>
            <button className={tab === "pending" ? "on" : ""} onClick={() => setTab("pending")}>
              待审{pending.length ? `（${pending.length}）` : ""}
            </button>
          </div>

          {tab === "info" && (
            <div className="dg-info">
              {!sel && (
                <div className="dg-hint">
                  点画布上的节点看详情；上传的文档会自动摘要、挂分类边（受控词表），
                  低置信相关边进待审队列。<br /><br />
                  图例：<span className="dg-dot blue" /> 文档
                  <span className="dg-dot teal" /> 分类
                  <span className="dg-dot purple" /> 项目
                </div>
              )}
              {selDoc && (
                <div className="dg-card">
                  <b className="dg-title">{String((selDoc as GDoc).title)}</b>
                  <span className={`dg-badge ${(selDoc as GDoc).status}`}>
                    {(selDoc as GDoc).status === "ready" ? "就绪"
                      : (selDoc as GDoc).status === "processing" ? "处理中"
                      : "失败"}
                  </span>
                  {(selDoc as GDoc).error && (
                    <p className="dg-err">{String((selDoc as GDoc).error)}</p>
                  )}
                  {(selDoc as GDoc).summary && (
                    <p className="dg-summary">{String((selDoc as GDoc).summary)}</p>
                  )}
                  {(selDoc as GDoc).keywords && (
                    <div className="dg-kws">
                      {(() => {
                        try {
                          const k = JSON.parse(String((selDoc as GDoc).keywords || "[]"));
                          return Array.isArray(k) ? k.map((x) => (
                            <span key={x} className="npv-item">{String(x)}</span>
                          )) : null;
                        } catch { return null; }
                      })()}
                    </div>
                  )}
                  <div className="dg-actions">
                    {(selDoc as GDoc).status === "failed" && (
                      <button className="pv-btn" disabled={busy}
                        onClick={() => void post(API_URL.retry, { id: sel!.id }, "已重试")}>
                        重试入库
                      </button>
                    )}
                    <button className="pv-btn danger" disabled={busy}
                      onClick={() => void post(API_URL.remove, { id: sel!.id }, "已删除")}>
                      删除
                    </button>
                  </div>
                  {String((selDoc as Record<string, unknown>).path || "") && (
                    <p className="dg-path">原件：{String((selDoc as Record<string, unknown>).path)}</p>
                  )}
                  {String((selDoc as Record<string, unknown>).text || "") && (
                    <pre className="dg-text">{String((selDoc as Record<string, unknown>).text)}</pre>
                  )}
                </div>
              )}
              {selNode && (
                <div className="dg-card">
                  <b className="dg-title">{selNode.name}</b>
                  <span className="dg-badge ready">{selNode.kind}</span>
                  <p className="dg-summary">词表节点，{selNode.degree} 条连接。</p>
                </div>
              )}
            </div>
          )}

          {tab === "pending" && (
            <div className="dg-pending">
              {!pending.length && <div className="dg-hint">队列是空的：没有待处置的边或新分类提议。</div>}
              {pending.map((p) => (
                <div key={p.id} className="dg-prow">
                  {p.kind === "node" ? (
                    <span className="dg-pk">新分类提议</span>
                  ) : (
                    <span className="dg-pk">低置信相关边（{(Number(p.data.weight) || 0).toFixed(2)}）</span>
                  )}
                  <p className="dg-preason">{p.reason}</p>
                  <div className="dg-actions">
                    <button className="pv-btn" disabled={busy}
                      onClick={() => void post(API_URL.pending, { id: p.id, action: "confirm" }, "已批准")}>
                      批准
                    </button>
                    <button className="pv-btn danger" disabled={busy}
                      onClick={() => void post(API_URL.pending, { id: p.id, action: "reject" }, "已驳回")}>
                      驳回
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
