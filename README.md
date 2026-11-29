# fastWork v2

生产级 Agent 全栈实现：**LangGraph 1.x 内核 + FastAPI 后端 + Next.js 16 / AI SDK 7 前端**。

与第一代 fastWork 的区别：第一代是零依赖、手写 ReAct 循环（教学用）；v2 全面换成主流生产框架，框架托管循环，人写的是图和接缝。

## 架构

```
浏览器 (Next.js 16 + React 19 + AI SDK 7 + assistant-ui)
   │  useChatRuntime → DefaultChatTransport → POST /api/chat (UIMessage[])
   ▼
FastAPI  (流式协议翻译层)
   │  stream_mode="messages" → UI Message Stream v1 (SSE)
   ▼
LangGraph create_agent
   │  model + tools + SQLite checkpointer
   ▼
数据层  SQLite（WAL 模式，单文件，重启不丢）
```

## 一键启动

```bat
start.bat        :: Windows
```

```bash
bash start.sh    :: macOS / Linux
```

首次启动自动装依赖。后端 `http://localhost:8000`，前端 `http://localhost:3000`。

需要有效的 `DEEPSEEK_API_KEY`（写进 `.env`）。本项目只走真实模型，不提供离线 Mock 降级。

## 容器化启动（主流部署方式）

生产部署用 Docker，前后端各一个镜像，不引入 Postgres / Redis 等额外服务：

```bash
cp .env.example .env      # 填入真实的 DEEPSEEK_API_KEY
docker compose up --build -d
```

- 后端 `http://localhost:8000`，前端 `http://localhost:3000`，健康检查 `/api/health`
- SQLite 的 `.db` / `.db-wal` / `.db-shm` 全部落在命名卷 `agent_data`，重建容器不丢会话
- `./workspace` 挂载到容器 `/workspace`，是工具读写的工作根；源码目录不被工具污染
- 前端浏览器直连后端 8000（CORS 白名单）；`NEXT_PUBLIC_API_URL` 是 `NEXT_PUBLIC_*` 变量，在构建时内联，换部署域名要改 `docker-compose.yml` 里 `web.build.args` 后重新 build
- 本地一键启动与容器化共用同一套代码和配置，仅运行方式不同

## 环境变量

复制 `.env.example` 为 `.env`：

| 变量 | 说明 | 默认 |
|---|---|---|
| `FW2_MODEL` | 模型，`deepseek:deepseek-chat` | DeepSeek |
| `FW2_DEEPSEEK_API_KEY` | API key（必填） | 空 |
| `FW2_SQLITE_PATH` | 会话持久化文件 | `data/checkpoints.sqlite` |
| `FW2_WORKSPACE` | 文件工具工作根 | `.` |

数据层只有一种 SQLite（WAL 模式）：零外部服务、重启不丢会话、50 人规模单库够用。不做多后端切换——那是框架能力，不是产品功能。

## 目录

```
app/
  config.py        pydantic-settings 配置
  tools.py         6 个 LangChain @tool 工具
  agent.py         create_agent 工厂 + SQLite checkpointer
api/
  main.py          FastAPI 端点 + SSE 流式响应
  stream_protocol.py  LangGraph 事件 → AI SDK 协议翻译
  files.py         工作区文件树 / 分段读取接口
web/
  app/page.tsx         C4E 主页 ↔ 工作台
  app/globals.css      全部样式（零 UI 库，加载快）
  components/
    Landing.tsx        C4E 大 logo 主页（用户特化）
    Workspace.tsx      三栏工作台 + useChatRuntime 基座
    AuiThread.tsx      assistant-ui 原语（Thread/Composer/Message）
    Sidebar.tsx        会话列表 + 工作区文件树
    ChatStream.tsx     工具 part 判定辅助
    TracePanel.tsx     右侧执行轨迹时间线
    FileModal.tsx      文件悬浮窗（用户特化）
    affectui/          ToolCallCard / ThinkingLoader / DecisionInbox（MIT，用户特化）
    api.ts / types.ts / aui-types.ts
  THIRD_PARTY_NOTICES.md  开源组件版权声明
  licenses/              MIT 许可证全文
  public/c4e-logo.png, c4e-icon.png, favicon.ico
tests/
  test_protocol.py 协议层单测（直接构造事件流，无模型依赖）
  test_api.py      FastAPI 基础端点测试
Dockerfile          后端镜像（uv 锁文件 + uvicorn）
docker-compose.yml  前后端编排 + SQLite 命名卷
.dockerignore       后端构建排除
web/Dockerfile      前端 standalone 多阶段镜像
web/.dockerignore   前端构建排除
workspace/          容器内默认工作区挂载点
```

## 关键设计

1. **协议翻译层**（`api/stream_protocol.py`）：AI SDK 官方允许 Python 自定义后端，只要产出兼容的 SSE 帧。这一层把 LangGraph 的 `(chunk, meta)` 翻译成 `text-delta` / `tool-input-available` / `tool-output-available` 等帧。
2. **多轮靠 checkpointer**：只传本轮新消息，`thread_id = session_id` 自动恢复历史——全量重传会导致消息重复。
3. **工具轨迹全量展开（用户特化）**：工具调用和结果作为独立协议帧推送；前端不只显示"已读取某文件"，而是把 `toolCallId`、状态、**完整输入参数**、**完整返回结果**全部展开，右侧执行轨迹面板同步时间线。这是和主流产品摘要式工具卡片的核心差异。
4. **数据层单一 SQLite**：WAL 模式，零外部服务、重启不丢会话。50 人规模单库够用，不做多后端切换——多后端是框架能力，不是产品功能。
5. **容器化是主流基线**：Dockerfile + compose 编排前后端；SQLite 的 `.db/-wal/-shm` 同一个命名卷，工作区单独 bind mount，不引入额外服务。
6. **C4E 品牌与悬浮窗（用户特化）**：复用老项目的大 logo 主页与 C4E 图标；文件查看用居中悬浮窗（带遮罩、ESC 关闭、200 行分段），不占用侧边栏。
7. **前端基座 assistant-ui + 过程组件 affectui**：对话状态机用 assistant-ui 的 `useChatRuntime`（MIT，13.5k stars，LangGraph 官方适配），工具卡片与思考阶段用 affectui 的 `ToolCallCard` / `ThinkingLoader`（MIT，单文件组件无外部依赖）。两者都是"先主流基座 + 特化过程展示"的组合；版权声明见 `web/THIRD_PARTY_NOTICES.md`。

## 当前能力边界

已落地：6 个基础工具、SQLite 多轮会话、流式协议、C4E 主页与三栏工作台、工具全量轨迹、文件悬浮窗、会话切换、容器化部署。

尚未落地（后续步骤，均为主流 Agent 标配能力）：上下文压缩、摘要/工作区长期记忆、MCP 客户端、Skill 加载器、`user_id` 隔离、会话列表持久化（当前内存 dict，重启丢失）、真异步 `astream`、文件上传/设置页。

## 测试

```bash
uv run python -c "...内联 runner..."
```

协议层 7 项单测（无模型、无 key 依赖）直接构造 `(chunk, meta)` 事件流，验证帧序列、工具参数累积、工具轨迹、逐块文本、SSE 格式、帧顺序；API 层 3 项测健康/状态/CORS/会话。聊天流式链路用真实 API 手动端到端验证。
