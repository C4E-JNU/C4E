import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "fastWork v2 · 生产级 Agent",
  description: "LangGraph + FastAPI + AI SDK 生产级全栈智能体",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
