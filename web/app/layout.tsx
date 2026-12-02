import type { Metadata } from "next";
import "./globals.css";
// KaTeX 的排版样式必须自己引：@streamdown/math 只负责把公式转成 KaTeX 的 DOM，
// 不提供 CSS。少了它 .katex-mathml 不会被隐藏，一个公式会显示成两遍
// （屏幕上是 "E = mc^E = mc2"），分数和上下标也全塌成一行。
import "katex/dist/katex.min.css";

export const metadata: Metadata = {
  title: "C4EAI fastWork · Computing for Environment Group",
  description: "C4E 智能体工作台 · LangGraph + FastAPI + AI SDK",
  icons: {
    icon: "/favicon.ico",
    apple: "/c4e-icon.png?v=2",
  },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
