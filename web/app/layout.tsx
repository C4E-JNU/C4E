import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "C4E Agent · fastWork v2",
  description: "C4E 智能体工作台 · LangGraph + FastAPI + AI SDK",
  icons: {
    icon: "/favicon.ico",
    apple: "/c4e-icon.png",
  },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
