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
  config.py        pydantic-settings 配置（环境变量 / 初始值）
  settings_store.py 运行时参数中心：schema + 默认值 + 类型校验 + 存 SQLite
  memory.py        三层记忆：全局 / 组内（.c4e/MEMORY.md）/ 会话备注 + 注入块
  paths.py         分组目录、会话级 cwd（ContextVar）
  db.py            分组 / 会话 / 设置 / 自动化 + 事件表 + 运行中登记
  events.py        会话事件日志（唯一真相）+ 消息派生 + 产物汇总 + 老数据迁移
  context.py       token 估算、大结果落盘（.spill）、预算
  snapshot.py      轮次前后目录指纹，算"这一轮改了什么"
  present.py       工具声明产出物（ContextVar，不污染上下文）
  tools.py         7 个 @tool + 渲染意图声明（TOOL_SPEC）
  agent.py         create_agent 工厂 + SQLite checkpointer + 摘要压缩中间件
  scheduler.py     定时任务（落库的 next_run，触发即建任务）
api/
  main.py          FastAPI 端点 + SSE 流式响应 + 事件落库
  recorder.py      SSE 帧 → 事件（turn/start → part/* → present → turn/diff → turn/end）
  stream_protocol.py  LangGraph 事件 → AI SDK 协议翻译
  files.py         分组目录文件树 / 分段读取接口
web/
  app/page.tsx         工作台入口
  app/globals.css      ZCode 色板与字号体系 + 全部样式
  components/
    Workspace.tsx      工作台外壳：头部 / 对话 / 产物面板 / 终端
    Sidebar.tsx        分组树：置顶区、组头菜单、拖拽换组、归档区
    ChatView.tsx       useChat 流 + 欢迎页 + 上下文页脚
    ToolCard.tsx       工具卡：按 intent（terminal/diff/search/read/web/generic）分发
    NewTaskDialog.tsx  新建任务：分组必填 + 目录选择
    TracePanel.tsx     产物（present + 轮次 diff）/ 文件树
    FileModal.tsx      文件悬浮窗（行号 gutter、分段读取）
    SearchPalette.tsx  任务搜索
    AutomationPage.tsx 定时任务管理
    SettingsPage.tsx   全屏设置：18 分区 + schema 驱动的参数控件 + 三层记忆编辑器
    zcode/             从 ZCode 逐字复制的 ai-elements 与 ui 原语 + shims
    affectui/          ToolCallCard 等（MIT；当前对话已改用 ToolCard，保留作审批面板备用）
  THIRD_PARTY_NOTICES.md  开源组件版权声明
tests/
  test_api.py      25 项：端点、事件派生、续传、产物双源、归档保护、双校验、置顶序、落盘、参数与记忆
Dockerfile / docker-compose.yml / web/Dockerfile
workspace/          默认工作区（分组目录建在它下面）
```

## 关键设计

1. **事件日志是唯一真相**（`app/events.py`）：每轮追加 `turn/start → assistant/start → part/* → tool/* → present → turn/diff → turn/end`，消息由 `derive_messages()` 派生，不再"写一份 messages 再录一份帧"。老 `messages` 表只作为迁移来源与兜底读，启动时无损转成事件（本地 6 个历史会话迁移后消息数逐一核对一致）。
2. **断点续传**：`GET /api/sessions/{id}/events?since=lastSeq`。流被中断时 `finally` 仍会把已收到的部分落库，前端"同步服务端进度"重新挂载即可看到半截回答与已完成的工具调用，而不是重来。
3. **工具按渲染意图分发**（`app/tools.py` 的 `TOOL_SPEC` → `GET /api/tools`）：六类意图 `generic/terminal/diff/search/read/web`，前端一套 `ToolCard` 覆盖全部工具，不再"一个工具一个 renderer"，也不再把工具名到中文名的映射硬编码在前端。
4. **上下文不是魔数**：预算、压缩方式（摘要 / 清理旧工具结果 / 关闭）、触发比、保留条数、送摘要上限、落盘阈值与首尾行数，全部来自 `settings_store.py`。`GET /api/settings/schema` 把参数清单（类型/范围/单位/说明）交给前端渲染——后端加参数，设置页自动多一行。`agent.py` 按参数指纹重建 agent（checkpointer 是进程级单例，重建不丢会话）。
5. **三层记忆，可读可改可关**：全局 `data/memory/GLOBAL.md`、组内 `<分组目录>/.c4e/MEMORY.md`、会话备注（`memories` 表）。注入走 `dynamic_prompt`，一轮只拼一次；空层不占位；每层可单独关闭注入。组内记忆每轮结束自动追加一行「时间 · 诉求 → 产出」，不额外调模型、不花 token，也可以手改。
6. **产物双源**：工具通过 `present.declare()` 声明产出（右侧标"本轮产出"），`snapshot.py` 在轮次前后比对目录指纹得到客观改动（标"新建/已修改"）；声明优先于 diff，删除的文件不算产物。`.spill` 与 `.c4e` 都是点目录，不参与快照、不出现在文件树。
7. **分组 = 项目文件夹，且有三条硬语义**：`group_id` 必须存在且会话 `workspace` 必须等于分组目录（启动时自愈，`/api/status` 的 `integrity` 恒为空）；置顶是全局有序集 `pin_order` 而非布尔；归档前查 `running_turns`，正在生成的任务返回 409，必须显式 `force` 才能归档。
8. **多轮靠 checkpointer**：只传本轮新消息，`thread_id = session_id` 自动恢复历史——全量重传会导致消息重复。
9. **数据层单一 SQLite**：WAL 模式，零外部服务、重启不丢会话。50 人规模单库够用，不做多后端切换——多后端是框架能力，不是产品功能。
10. **容器化是主流基线**：Dockerfile + compose 编排前后端；SQLite 的 `.db/-wal/-shm` 同一个命名卷，工作区单独 bind mount，不引入额外服务。

## 当前能力边界

已落地：7 个工具 + 意图化工具卡、事件日志与派生消息、断点续传、分组/项目文件夹与拖拽换组、产物双源、三层记忆与全参数上下文配置、定时任务、全屏设置与服务端持久化、文件悬浮窗、容器化部署。

尚未落地（均为主流 Agent 标配，按优先级）：MCP 客户端与插件市场（需把 `tools/list` 并进 LangGraph 工具集）、审批与沙箱（DSH 的 `allowed-once` 语义）、子智能体面板、终端 PTY、消息级操作（重试/编辑/队列）。

## 测试

```bash
PYTHONPATH=. uv run --with pytest python -m pytest tests -q      # 25 passed
cd web && npx tsc --noEmit                                        # 0 error
```

覆盖：健康/状态/CORS、会话 CRUD、分组生命周期、事件派生顺序、按 seq 增量续传、产物双源合并、运行中归档 409、分组-目录双校验自愈、全局置顶序、大结果落盘与快照隔离、参数 schema 与越界钳制、三层记忆注入与开关、记忆截断、组内进度自动记录、预算/触发点/落盘参数生效。真实模型链路用 `POST /api/chat` 手动端到端验证（本轮验证：全局记忆写「名字是 M1N1」→ 模型自称 M1N1，证明注入生效；组内记忆在轮次结束后自动追加一行）。
