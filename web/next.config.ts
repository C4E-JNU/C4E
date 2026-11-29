import type { NextConfig } from "next";

const config: NextConfig = {
  // Next.js 作为前端壳，直接连后端 FastAPI。
  // 不设 rewrite，让浏览器跨域直连 8000 端口（FastAPI 已配 CORS 白名单）——
  // 这样职责边界最清晰，也便于分别部署前后端。
  // 容器化必须：standalone 输出只带运行所需的最小 node_modules
  output: "standalone",
  reactStrictMode: true,
  // 关掉右下角的开发指示器，避免遮挡界面
  devIndicators: false,
};

export default config;
