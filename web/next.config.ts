import type { NextConfig } from "next";

const config: NextConfig = {
  // Next.js 作为前端壳，直接连后端 FastAPI。
  // 不设 rewrite，让浏览器跨域直连 8000 端口（FastAPI 已配 CORS 白名单）——
  // 这样职责边界最清晰，也便于分别部署前后端。
  // 两种产物：
  // - 默认 standalone：前后端分开部署（next start）
  // - NEXT_OUTPUT=export：纯静态 out/，由 FastAPI 直接托管，桌面端与单容器都用它
  output: process.env.NEXT_OUTPUT === "export" ? "export" : "standalone",
  images: { unoptimized: true },
  reactStrictMode: true,
  // 关掉右下角的开发指示器，避免遮挡界面
  devIndicators: false,
};

export default config;
