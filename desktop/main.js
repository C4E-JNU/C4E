/**
 * C4E Agent 桌面壳（Electron）。
 *
 * 为什么不把前端塞进 Electron 的 file:// 里：
 * 静态站点用相对路径 /api 请求后端，file:// 下没有同源后端，CORS 会变成 origin:null，
 * 还拿不到 localhost 的 cookie。正确做法是让后端同时托管 UI 与 API，
 * 桌面壳只负责"拉起后端 → 打开 http://127.0.0.1:端口"。
 * 这样 Web、桌面、容器三种形态跑的是同一份代码，只有一个地址差异。
 *
 * 进程生命周期：
 * - 启动：挑一个空闲端口 → spawn uvicorn → 轮询 /api/health → loadURL
 * - 退出：kill 整个进程树（Windows 用 taskkill /T，否则会留下孤儿 python）
 */
const { app, BrowserWindow, Menu, dialog, ipcMain, shell } = require("electron");
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");

const isDev = !app.isPackaged;
const ROOT = isDev ? path.join(__dirname, "..") : path.join(process.resourcesPath, "backend");
const USER_DATA = app.getPath("userData");
const LOG_FILE = path.join(USER_DATA, "backend.log");

let backend = null;
let win = null;
let baseUrl = "";

ipcMain.handle("app:version", () => app.getVersion());

function log(line) {
  try {
    fs.appendFileSync(LOG_FILE, `[${new Date().toISOString()}] ${line}\n`);
  } catch {
    /* 日志写不了不能影响启动 */
  }
}

/** 让系统分配一个空闲端口：硬编码 8000 会和用户已经跑着的服务撞车 */
function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

function pythonPath() {
  if (process.env.FW2_PYTHON) return { cmd: process.env.FW2_PYTHON, args: [] };
  // 打包形态优先用随包分发的独立后端（PyInstaller 产物）
  const bundled = path.join(ROOT, process.platform === "win32" ? "fastwork-backend.exe" : "fastwork-backend");
  if (!isDev && fs.existsSync(bundled)) return { cmd: bundled, args: [] };
  // 开发形态用仓库里的虚拟环境，避免"系统 python 没装依赖"
  const venv = path.join(
    ROOT,
    ".venv",
    process.platform === "win32" ? "Scripts/python.exe" : "bin/python",
  );
  if (fs.existsSync(venv)) return { cmd: venv, args: [] };
  return { cmd: process.platform === "win32" ? "python" : "python3", args: [] };
}

function startBackend(port) {
  const { cmd, args } = pythonPath();
  const dataDir = path.join(USER_DATA, "data");
  const workspace = path.join(USER_DATA, "workspace");
  fs.mkdirSync(dataDir, { recursive: true });
  fs.mkdirSync(workspace, { recursive: true });

  const env = {
    ...process.env,
    FW2_DATA_DIR: dataDir,
    FW2_SQLITE_PATH: path.join(dataDir, "checkpoints.sqlite"),
    FW2_WORKSPACE: workspace,
    FW2_STATIC_DIR: path.join(ROOT, "web", "out"),
    PYTHONUNBUFFERED: "1",
  };
  log(`spawn ${cmd} ${args.join(" ")} uvicorn :${port} cwd=${ROOT}`);

  backend = spawn(
    cmd,
    [...args, "-m", "uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", String(port)],
    { cwd: ROOT, env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] },
  );
  backend.stdout.on("data", (b) => log(`out ${b.toString().trimEnd()}`));
  backend.stderr.on("data", (b) => log(`err ${b.toString().trimEnd()}`));
  backend.on("exit", (code, signal) => {
    log(`backend exit code=${code} signal=${signal}`);
    backend = null;
    if (!app.isQuitting) {
      dialog.showErrorBox(
        "内核已退出",
        `本地服务意外停止（code=${code}）。日志：${LOG_FILE}\n可尝试重启应用。`,
      );
    }
  });
}

function stopBackend() {
  if (!backend) return;
  const pid = backend.pid;
  try {
    if (process.platform === "win32") {
      spawnSync("taskkill", ["/F", "/T", "/PID", String(pid)], { windowsHide: true });
    } else {
      process.kill(-pid, "SIGTERM");
    }
  } catch (err) {
    log(`stop backend failed: ${err}`);
  }
  backend = null;
}

async function waitForHealth(port, timeoutMs = 90000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (!backend) throw new Error("后端进程已退出，请查看日志");
    try {
      const r = await fetch(`http://127.0.0.1:${port}/api/health`);
      if (r.ok) return true;
    } catch {
      /* 还没起来 */
    }
    await new Promise((r) => setTimeout(r, 400));
  }
  throw new Error("内核启动超时（90s）。请查看日志：" + LOG_FILE);
}

function splash() {
  const html = `<!doctype html><html><head><meta charset="utf-8"><style>
    html,body{height:100%;margin:0;background:#f8f8f8;color:#404040;
      font:13px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
      display:grid;place-items:center}
    .box{display:flex;flex-direction:column;align-items:center;gap:14px}
    .bar{width:180px;height:2px;background:#00000014;overflow:hidden;border-radius:2px}
    .bar i{display:block;width:40%;height:100%;background:#000;animation:m 1.1s ease-in-out infinite}
    @keyframes m{0%{transform:translateX(-100%)}100%{transform:translateX(350%)}}
    small{color:#40404066}
  </style></head><body><div class="box">
    <img src="data:image/svg+xml;utf8,${encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" rx="16" fill="#111"/><text x="32" y="42" font-size="20" font-family="Arial" fill="#fff" text-anchor="middle">C4E</text></svg>',
    )}" width="56" height="56" alt=""/>
    <div>正在启动本地内核…</div><div class="bar"><i></i></div>
    <small>首次启动需要加载模型与数据库</small>
  </div></body></html>`;
  return "data:text/html;charset=utf-8," + encodeURIComponent(html);
}

function createWindow() {
  win = new BrowserWindow({
    width: 1320,
    height: 880,
    minWidth: 980,
    minHeight: 640,
    backgroundColor: "#f8f8f8",
    title: "C4E Agent",
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      spellcheck: false,
    },
  });

  win.once("ready-to-show", () => win.show());
  win.loadURL(splash());

  // 网页里的外链走系统浏览器：不要在应用窗口里把用户带走
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/i.test(url)) shell.openExternal(url);
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (event, url) => {
    if (baseUrl && !url.startsWith(baseUrl) && /^https?:/i.test(url)) {
      event.preventDefault();
      shell.openExternal(url);
    }
  });

  // 开发时保留刷新与开发者工具，正式包只留最小菜单
  const template = isDev
    ? [
        {
          label: "视图",
          submenu: [
            { role: "reload" },
            { role: "forceReload" },
            { role: "toggleDevTools" },
            { type: "separator" },
            { role: "resetZoom" },
            { role: "zoomIn" },
            { role: "zoomOut" },
          ],
        },
      ]
    : [];
  Menu.setApplicationMenu(template.length ? Menu.buildFromTemplate(template) : null);
}

async function boot() {
  createWindow();
  try {
    const port = await freePort();
    startBackend(port);
    await waitForHealth(port);
    baseUrl = `http://127.0.0.1:${port}`;
    log(`ui ready at ${baseUrl}`);
    await win.loadURL(baseUrl);
  } catch (err) {
    log(`boot failed: ${err.stack || err}`);
    dialog.showErrorBox("启动失败", String(err.message || err) + `\n\n日志：${LOG_FILE}`);
    app.quit();
  }
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (win) {
      if (win.isMinimized()) win.restore();
      win.focus();
    }
  });

  app.whenReady().then(boot);

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) void boot();
  });

  app.on("before-quit", () => {
    app.isQuitting = true;
    stopBackend();
  });

  app.on("window-all-closed", () => {
    app.isQuitting = true;
    stopBackend();
    if (process.platform !== "darwin") app.quit();
  });
}
