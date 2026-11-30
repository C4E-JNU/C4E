"use client";

/**
 * 可拖动 / 可缩放的悬浮窗（文件预览等用完即走的窗口）。
 *
 * 为什么不用模态：模态带一层遮罩 + 模糊，用户打开文件时既不能拖，也不能继续
 * 在对话里让智能体干活——"边看文件边指挥"这条主流程直接断了（用户明确要求）。
 * 主流对照：ZCode 的文件面板是停靠式分栏（react-resizable-panels），WorkBuddy 是
 * 浮层；我们选浮层，因为同一个文件可能在两个分组之间来回看，停靠会把主对话挤没。
 *
 * 实现细节（都是踩过的坑）：
 * - 拖动用 Pointer Events + setPointerCapture：鼠标移出窗口也跟手，不用在 window
 *   上挂 mousemove，松手自动释放。
 * - 尺寸/位置存 localStorage：下次打开同一类窗口还在原处，符合"窗口"的直觉；
 *   但每次挂载都要按当前视口夹一次，否则换分辨率后窗口会跑到屏幕外。
 * - 双击标题栏最大化/还原（和桌面窗口一致），Esc 关闭。
 * - 拖动时给 body 加 cursor 与 user-select:none，避免选中正文里的文字。
 */

import { useCallback, useEffect, useRef, useState } from "react";

type Props = {
  title: string;
  subtitle?: React.ReactNode;
  /** 标题栏右侧的操作按钮（复制/下载/关闭等由调用方决定） */
  ops?: React.ReactNode;
  onClose: () => void;
  /** 同一类窗口共用一个存储键，记住上一次的位置与尺寸 */
  storageKey?: string;
  defaultWidth?: number;
  defaultHeight?: number;
  children: React.ReactNode;
  footer?: React.ReactNode;
  /** 最小尺寸，防止缩到没法用 */
  minWidth?: number;
  minHeight?: number;
};

type Box = { x: number; y: number; w: number; h: number };

const PAD = 8;

function clampBox(b: Box, minW: number, minH: number): Box {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const w = Math.max(minW, Math.min(b.w, vw - PAD * 2));
  const h = Math.max(minH, Math.min(b.h, vh - PAD * 2));
  // 至少留 120px 在视口里，避免窗口被拖到完全看不见
  const x = Math.max(-w + 120, Math.min(b.x, vw - 120));
  const y = Math.max(0, Math.min(b.y, vh - 40));
  return { x, y, w, h };
}

export default function FloatWindow({
  title,
  subtitle,
  ops,
  onClose,
  storageKey = "c4e.win.default",
  defaultWidth = 980,
  defaultHeight = 720,
  children,
  footer,
  minWidth = 380,
  minHeight = 260,
}: Props) {
  const [box, setBox] = useState<Box | null>(null);
  const [maxed, setMaxed] = useState(false);
  /** 最大化前的窗口，还原时用 */
  const restoreRef = useRef<Box | null>(null);

  // 初始位置：优先 localStorage，其次视口居中偏上
  useEffect(() => {
    let saved: Box | null = null;
    try {
      const raw = localStorage.getItem(storageKey);
      if (raw) saved = JSON.parse(raw) as Box;
    } catch { /* 坏数据就当没存过 */ }
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const w = Math.min(defaultWidth, vw - 80);
    const h = Math.min(defaultHeight, vh - 80);
    const base: Box = saved ?? { x: Math.round((vw - w) / 2), y: Math.round((vh - h) / 2 - 20), w, h };
    setBox(clampBox(base, minWidth, minHeight));
  }, [storageKey, defaultWidth, defaultHeight, minWidth, minHeight]);

  const save = useCallback(
    (b: Box) => {
      try {
        localStorage.setItem(storageKey, JSON.stringify(b));
      } catch { /* 隐私模式写不了，忽略 */ }
    },
    [storageKey],
  );

  // 视口变化时重新夹一次，避免窗口掉到屏幕外
  useEffect(() => {
    const onResize = () => setBox((b) => (b ? clampBox(b, minWidth, minHeight) : b));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [minWidth, minHeight]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  /** 拖动标题栏。dx/dy 用起点差值算，避免累积误差 */
  const startDrag = useCallback(
    (e: React.PointerEvent) => {
      if (maxed) return;
      // 点在按钮上不启动拖动
      if ((e.target as HTMLElement).closest("button,a,input,select")) return;
      const start = box;
      if (!start) return;
      e.preventDefault();
      const sx = e.clientX;
      const sy = e.clientY;
      document.body.classList.add("fw-dragging");
      // 监听挂在 window 上而不是标题栏本身：指针一旦移出标题栏（拖动时必然发生），
      // 挂在元素上的 pointermove 就收不到了。setPointerCapture 在合成事件/无活动
      // 指针时会抛 InvalidPointerId，也不该成为拖动的必要条件。
      const move = (ev: PointerEvent) => {
        setBox(
          clampBox(
            { ...start, x: start.x + (ev.clientX - sx), y: start.y + (ev.clientY - sy) },
            minWidth,
            minHeight,
          ),
        );
      };
      const up = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        window.removeEventListener("pointercancel", up);
        document.body.classList.remove("fw-dragging");
        setBox((b) => {
          if (b) save(b);
          return b;
        });
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
      window.addEventListener("pointercancel", up);
    },
    [box, maxed, minWidth, minHeight, save],
  );

  /** 右下角/右缘/下缘手柄缩放；dir 决定改哪条边 */
  const startResize = useCallback(
    (dir: "se" | "e" | "s") => (e: React.PointerEvent) => {
      const start = box;
      if (!start) return;
      e.preventDefault();
      e.stopPropagation();
      const sx = e.clientX;
      const sy = e.clientY;
      document.body.classList.add("fw-resizing");
      const move = (ev: PointerEvent) => {
        const w = dir === "s" ? start.w : start.w + (ev.clientX - sx);
        const h = dir === "e" ? start.h : start.h + (ev.clientY - sy);
        setBox(clampBox({ ...start, w, h }, minWidth, minHeight));
      };
      const up = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        window.removeEventListener("pointercancel", up);
        document.body.classList.remove("fw-resizing");
        setBox((b) => {
          if (b) save(b);
          return b;
        });
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
      window.addEventListener("pointercancel", up);
    },
    [box, minWidth, minHeight, save],
  );

  function toggleMax() {
    if (!box) return;
    if (maxed && restoreRef.current) {
      setBox(clampBox(restoreRef.current, minWidth, minHeight));
      setMaxed(false);
      return;
    }
    restoreRef.current = box;
    setBox({ x: PAD, y: PAD, w: window.innerWidth - PAD * 2, h: window.innerHeight - PAD * 2 });
    setMaxed(true);
  }

  if (!box) return null;

  return (
    <div
      className={`fw${maxed ? " maxed" : ""}`}
      style={{ left: box.x, top: box.y, width: box.w, height: box.h }}
      role="dialog"
      aria-label={title}
    >
      <div className="fw-head" onPointerDown={startDrag} onDoubleClick={toggleMax}>
        <div className="fw-title">
          <b title={title}>{title}</b>
          {subtitle && <small>{subtitle}</small>}
        </div>
        <div className="fw-ops">
          {ops}
          {!maxed && (
            <button className="icon-btn" title="最大化" onClick={toggleMax}>
              <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth={1.7} strokeLinecap="round">
                <rect x="4" y="4" width="16" height="16" rx="2" />
              </svg>
            </button>
          )}
          <button className="icon-btn" title="关闭（Esc）" onClick={onClose}>×</button>
        </div>
      </div>

      <div className="fw-body">{children}</div>
      {footer && <div className="fw-foot">{footer}</div>}

      {!maxed && (
        <>
          <span className="fw-h fw-h-e" onPointerDown={startResize("e")} />
          <span className="fw-h fw-h-s" onPointerDown={startResize("s")} />
          <span className="fw-h fw-h-se" onPointerDown={startResize("se")} title="拖动缩放" />
        </>
      )}
    </div>
  );
}
