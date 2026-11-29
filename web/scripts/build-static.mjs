/**
 * 静态构建：产出 web/out，由 FastAPI 托管。
 *
 * 为什么单独一个脚本而不是 "NEXT_OUTPUT=export next build"：
 * Windows 的 cmd 不认环境变量前缀，跨平台脚本必须自己设 env。
 * 同时把 API 地址固定成同源相对路径 /api/chat——静态站点不知道自己部署在哪个端口，
 * 写死 localhost:8000 会让桌面端和容器里的请求打错地方。
 */
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..");

const next = require.resolve("next/dist/bin/next");
const res = spawnSync(process.execPath, [next, "build"], {
  cwd: root,
  stdio: "inherit",
  env: {
    ...process.env,
    NEXT_OUTPUT: "export",
    NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL || "/api/chat",
    NEXT_TELEMETRY_DISABLED: "1",
  },
});
process.exit(res.status ?? 1);
