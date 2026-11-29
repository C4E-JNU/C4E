# 桌面端（Electron）

桌面壳只做三件事：挑空闲端口、拉起本地内核、打开界面。UI 与 API 由同一个
FastAPI 进程托管（`web/out` 静态产物），因此 Web / 桌面 / 容器跑的是同一份代码。

## 开发运行

```bash
# 1. 在仓库根目录构建静态前端（产物 web/out）
cd web && npm run build:static && cd ..

# 2. 安装桌面依赖（首次约 100MB）
cd desktop && npm install

# 3. 启动
npm start
```

要求：仓库根目录存在 `.venv`（`uv sync` 或 `pip install -e .`），
或设置 `FW2_PYTHON` 指向一个装了依赖的 Python。

## 数据位置

桌面端不复用仓库里的 `data/` 与 `workspace/`，而是写到系统用户目录：

- Windows：`%APPDATA%/c4e-agent-desktop/data`、`.../workspace`
- macOS：`~/Library/Application Support/c4e-agent-desktop/...`

日志：同目录下 `backend.log`。这符合桌面应用惯例——升级/重装不碰用户数据。

## 打包

```bash
npm install
npm run dist:win     # 生成 desktop/release/*.exe
```

打包会把 `app/`、`api/`、`web/out/` 作为 `extraResources` 放进安装包。
默认仍然使用**系统/仓库里的 Python**：Electron 不带 Python 运行时。

如果要发给没有 Python 环境的同事，用 `build_backend.py` 把后端打成单文件：

```bash
python desktop/build_backend.py
# 产物：desktop/release-backend/fastwork-backend(.exe)
# 复制到安装包的 resources/backend/ 下，main.js 会优先使用它
```

## 为什么不用 Tauri

ZCode 与 WorkBuddy 都用 Electron：Node 生态、系统 WebView 差异小、
打包链路成熟。Tauri 体积更小，但需要 Rust 工具链，且 Windows WebView2
的版本差异会直接变成"用户那边白屏"。这个项目优先可交付，不优先安装包大小。
