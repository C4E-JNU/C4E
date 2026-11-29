"use client";

type Props = { onEnter: () => void };

export default function Landing({ onEnter }: Props) {
  return (
    <div className="landing">
      <div className="landing-aurora" aria-hidden="true" />
      <div className="landing-inner">
        <img src="/c4e-logo.png" alt="C4E" className="landing-logo" />
        <div className="landing-wordmark">TruthCross</div>
        <div className="landing-subtitle">FASTWORK V2 · RESEARCH AGENT</div>
        <button className="landing-cta" onClick={onEnter}>
          进入工作台 <span aria-hidden="true">→</span>
        </button>
        <div className="landing-stack">LangGraph · FastAPI · AI SDK</div>
      </div>
      <div className="landing-footer">C4E · 为科研而生的智能体</div>
    </div>
  );
}
