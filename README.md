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
start.bat            :: Windows：构建前端 + 单端口启动 :8000
start.bat dev        :: Windows：后端 :8000 热重载 + 前端 :3000 热更新
start.bat build      :: 只重建前端产物，不启动
```

```bash
bash start.sh        # macOS / Linux，参数同上：dev / build
```

首次启动自动装依赖并构建前端静态产物，然后打开 `http://localhost:8000`。
界面与 API 由同一个 FastAPI 进程托管（`web/out` 挂到 `/`），没有 3000/8000 两个地址，
也就没有跨域与"前端连错端口"这一类问题。

**改前端代码后必须重新构建**：生产模式托管的是 `web/out` 里的静态文件，源码改了不会自动生效。
要么 `start.bat build`（约 20 秒），要么用 `start.bat dev` 走热更新——
这也是唯一会让人误判成"我的修改没起作用"的地方，脚本启动时会把这句话打出来。

开发模式（热更新）仍然是两个进程：

```bash
uv run uvicorn api.main:app --port 8000 --reload
cd web && npm run dev        # http://localhost:3000
```

前端默认把请求打到 `http://localhost:8000`（`web/components/api.ts` 里 `NEXT_PUBLIC_API_URL`
的默认值），后端 CORS 已放行 `http://localhost:3000`。`build:static` 时则强制改成同源
`/api/chat`——静态站点不知道自己会被部署到哪个端口，写死地址在容器和桌面端里一定会打错地方。

需要有效的 `DEEPSEEK_API_KEY`（写进 `.env`）。本项目只走真实模型，不提供离线 Mock 降级。

### 为什么要从项目根启动，或者根本不用管

`sqlite_path` / `data_dir` / `workspace` / `static_dir` 四个路径以前是裸相对路径，只在
"当前目录恰好是项目根"时才对。从别处 `uvicorn api.main:app`，或者 IDE 里用别的 Working
directory 跑，会出两类很难定位的事故：数据库落到别处（历史会话全空），以及 `web/out`
找不到（首页 404 但 `/api` 一切正常）。

现在 `app/config.py` 用 `PROJECT_ROOT = Path(__file__).parent.parent` 反推项目根，在
`model_validator(mode="after")` 里把相对路径统一改写成绝对路径——与启动目录彻底解耦，
20 多处 `Path(settings.xxx)` 调用点一行都不用动；环境变量里给绝对路径则原样保留
（容器挂载、自定义数据目录）。主流都是锚定包/项目根（Next 的配置目录、Django 的 `BASE_DIR`），
不依赖 cwd。

## 容器化启动（主流部署方式）

生产部署用 Docker，**一个镜像一个端口**（Node 只用于构建阶段），不引入 Postgres / Redis：

```bash
cp .env.example .env      # 填入真实的 DEEPSEEK_API_KEY
docker compose up --build -d
```

- 打开 `http://localhost:8000` 就是完整应用，健康检查 `/api/health`
- 容器以非 root（uid 10001）运行，只有 `/data` 与 `/workspace` 可写
- SQLite 的 `.db` / `.db-wal` / `.db-shm` 全部落在命名卷 `agent_data`，重建容器不丢会话
- `./workspace` 挂载到容器 `/workspace`，是工具读写的工作根；源码目录不被工具污染
- 本地一键启动、桌面端与容器共用同一份静态产物，只有"谁托管"不同

## 桌面端

`desktop/` 是 Electron 壳：挑一个空闲端口、拉起本地内核、打开同一个界面。
数据写到系统用户目录（`%APPDATA%/c4e-agent-desktop`），升级/重装不碰用户文件。

```bash
cd web && npm run build:static && cd ../desktop
npm install && npm start        # 开发
npm run dist:win                # 打包安装程序
```

详见 `desktop/README.md`（含用 PyInstaller 打包无 Python 环境版本的脚本）。

## 环境变量

复制 `.env.example` 为 `.env`：

| 变量 | 说明 | 默认 |
|---|---|---|
| `FW2_MODEL` | 模型，`供应商:模型id` | `deepseek:deepseek-flash` |
| `FW2_DEEPSEEK_API_KEY` | API key（也可在设置页里配） | 空 |
| `FW2_SQLITE_PATH` | 会话持久化文件 | `data/checkpoints.sqlite` |
| `FW2_DATA_DIR` | 数据目录（分组技能/工具/工作流/图谱） | `data` |
| `FW2_WORKSPACE` | 分组文件夹的父目录 | `workspace` |
| `FW2_STATIC_DIR` | 前端静态产物 | `web/out` |
| `TRUTHCROSS_GRAPH` | 图谱导入源目录（供 `scripts/import_graph.py` 用） | 内置的论文数据路径 |

四个路径变量写相对路径时以**项目根**为锚（不是当前目录），见「一键启动」里的说明；给绝对路径则原样使用。

数据层只有一种 SQLite（WAL 模式）：零外部服务、重启不丢会话、50 人规模单库够用。不做多后端切换——那是框架能力，不是产品功能。

**知识图谱要单独导一次**（97MB，不进仓库）：

```bash
python scripts/import_graph.py            # 读 TRUTHCROSS_GRAPH，写到 data/graph/truthcross.sqlite
python scripts/import_graph.py --check    # 只统计：30 标签 / 30 关系各多少
```

没导库时五个 `graph_*` 工具会明确回"还没导入"，系统提示里也不会注入图谱那一段——
不会出现"模型以为能查、结果查了个空的"。

## 模型供应商：自定义配置

模型不写死在代码里，也不只支持一家。`data/providers.json` 存供应商与密钥，
设置页「模型设置」就是它的图形界面（左列表选供应商，右侧填端点/密钥、加模型卡片）。

- **新增供应商**：点「自定义」，填 API 域名（base_url）、密钥、模型 id 即可。
  走 OpenAI 兼容协议的一律能用（DeepSeek / Kimi / 智谱 / 通义 / 硅基流动 / OpenRouter / Ollama / vLLM…）
- **测试连接**：不落盘先探活，失败会把上游的状态码与报错原样带回来，不会只说"失败了"
- **密钥三态**：输入框留空 = 不改动已存密钥；显示 `sk-8••••••9182` = 库里已有；点「移除」才真删。
  `GET /api/providers` 永远只回掩码，明文不出后端
- **模型卡片**：一个供应商下可以有多个模型，点一下即切换；「在底部的模型选择器里显示这家」
  决定它出不出现在对话框底部的快捷切换里
- **客户端分派**：`client` 字段决定用哪个 LangChain 客户端——`deepseek` 走 `ChatDeepSeek`，
  `openai` 走 `ChatOpenAI`（`base_url` 指哪打哪）。新增协议只在 `app/providers.py` 加一个分支
- **缓存失效**：模型缓存指纹里带了 `providers.revision()`，改完供应商立刻生效，不用重启

图谱库存在时，系统提示里还会多一段图谱用法——没导库就不注入，不会出现"模型以为能查、
结果查了个空"。

## 目录

```
app/
  config.py        pydantic-settings 配置（环境变量 / 初始值）
  settings_store.py 运行时参数中心：schema + 默认值 + 类型校验 + 存 SQLite
  providers.py     模型供应商：data/providers.json + 密钥掩码 + 客户端分派（deepseek/openai）
  memory.py        三层记忆：全局 / 组内（.c4e/MEMORY.md）/ 会话备注 + 注入块
  paths.py         分组目录、会话级 cwd（ContextVar）
  db.py            分组 / 会话 / 设置 / 自动化 + 事件表 + 运行中登记
  events.py        会话事件日志（唯一真相）+ 消息派生 + 产物汇总 + 老数据迁移
  context.py       token 估算、大结果落盘（.spill）、预算、占用明细 breakdown
  compact.py       上下文压缩核心：分层裁剪（先裁旧工具结果）+ 摘要 + 压缩记录进事件日志
  env_context.py   运行时上下文：本地时间/时区、距上条消息间隔、工作目录、git 概况
  instructions.py  AGENTS.md 链式发现（项目级 + 用户级，向上到根，按字节预算装箱）
  snapshot.py      轮次前后目录指纹，算"这一轮改了什么"
  present.py       工具声明产出物（ContextVar，不污染上下文）
  auth.py          本地账户：PBKDF2 口令 + 随机令牌（只存摘要）+ 注册/登录/改资料
  custom_tools.py  工具开关（tools.disabled）+ 自定义命令行工具（data/tools/*.json）
  workflows.py     工作流：几步子智能体串行，支持 {{input}} / {{prev}}
  graph.py         知识图谱查询：schema / 搜索 / 节点 / 邻居 / 只读 SQL（SQLite，mode=ro）
  library.py       共享资料库：文件夹树（邻接表+物化路径+intro 导航）+ 条目 CRUD + 4 个工具（搬自老项目）
  docgraph.py      图谱库：文档/词表/边/待审四表 + A-MEM 式织边 + BM25×语义混合检索 + 5 个工具
  docgraph_ingest.py  入库流水线：解析层（txt/md/pdf/docx/图片 VLM 打标）+ 短/长文档两路 + 织边
  xwiki.py         XWiki REST 客户端：XWQL 检索 + 拆词打分 + 页面/附件读写（搬自老项目，async→sync）
  tunnel.py        远程访问：frp 出站隧道（data/tunnel.json 配置 + pid 跨进程状态，搬自老项目）
  permissions.py   权限引擎：沙箱模式 / 审批策略 / 一次性授权 / 审计 / 工具守卫
  shell.py         受约束的命令执行：拒绝列表、超时杀进程树、输出上限、密钥过滤
  web.py           联网：搜索（Bing RSS / SearXNG / Tavily / Exa）+ 抓取（SSRF 防护）
  search.py        全局搜索：任务 / 消息 / 文件 / 分组，来源一并返回
  tools.py         11 个 @tool + 渲染意图声明（TOOL_SPEC）；图谱/资料库/XWiki 工具并入同一张表
  agent.py         create_agent 工厂 + checkpointer + 压缩中间件 + 权限守卫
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
    DraftGroupPicker.tsx 新建任务页顶栏的落点分组选择器（默认选中当前分组）
    TracePanel.tsx     产物（present + 轮次 diff）/ 文件树
    FileModal.tsx      文件悬浮窗（行号 gutter、分段读取；可拖动可缩放、无背景模糊）
    FloatWindow.tsx    通用悬浮窗外壳：拖动/缩放/双击最大化，位置尺寸存 localStorage
    AuthDialog.tsx     登录 / 注册 / 资料三合一（含本机应急解锁）
    ToolsSection.tsx   工具页：逐项开关、整行可点、分组批量、自定义命令行工具表单
    SkillsSection.tsx  技能页：新建 / 编辑 / 删除 SKILL.md
    ProvidersSection.tsx 模型供应商页：左列表 + 右面板（端点/密钥/模型卡片/测试连接）
    WorkflowsSection.tsx 工作流页：步骤编辑 + 同步运行 + 每步产出（markdown 渲染/复制）
    clipboard.ts       复制到剪贴板（非安全上下文降级到 execCommand）
    Permissions.tsx    权限选择器 + 审批卡（允许一次 / 本会话总是允许 / 拒绝）
    SearchPalette.tsx  全局搜索：任务/消息/文件/网页，带来源
    MemoryQuick.tsx    三层记忆快捷编辑（2026-12-01 用户要求：挂在右侧面板「记忆」页）
    AutomationPage.tsx 自动化内容区（已并入设置页，2026-12-01 用户要求）
    settings.ts        前端本地偏好（主题/字号/左侧栏钉选）
    settingsNav.ts     设置栏目表（设置页导航与左侧快捷入口共用一份 id/图标）
    SettingsPage.tsx   全屏设置：16 分区 + schema 驱动参数 + 三层记忆 + 权限预设 + 侧边栏自定义
    zcode/             从 ZCode 逐字复制的 ai-elements 与 ui 原语 + shims
    SubagentPanel.tsx  子智能体面板（data-subagent 快照 → 步骤 + 报告）
    AgentsSection.tsx  自定义子智能体：清单 + 表单（提示词/工具/模型/步数/颜色/作用域）
    ChatOutline.tsx    右缘对话历史标尺（按轮次在全文中的相对位置摆放，悬停展开成可点列表）
  THIRD_PARTY_NOTICES.md  开源组件版权声明
desktop/           Electron 壳：拉起本地内核 + 打包配置 + PyInstaller 脚本
scripts/
  import_graph.py  TruthCross 图谱导入器：graph_export/*.json → data/graph/truthcross.sqlite
tests/
  test_api.py        端点、事件、续传、产物、分组、参数与记忆、权限与审批、搜索、SSRF
  test_subagent.py   子智能体：工具集边界（只读/防递归）、开关联动、快照发射
  test_history.py    编辑/重新生成：锚点定位、日志截断、内核投影重建、连续操作
  test_p0.py         P0 批次：todo 校验、glob、后台任务生命周期、上传与重名去重
  test_p1.py         P1 批次：技能发现/加载、计划模式拦截与往返、检查点还原/裁剪、回滚端点
  test_hooks.py      Hooks：两层配置、matcher 三态、输出协议、信任门禁、审计
  test_multimodal.py 图片输入：magic bytes 嗅探、落盘引用、adapter、非视觉降级、事件派生
  test_v9_freedom.py 账户口令/令牌/越权、工具开关过滤、自定义工具建模与校验、技能增删改名、工作流校验与占位符串联
  test_graph.py      图谱：导入计数、名字抽取、同名聚合、属性裁剪、方向查询、只读防护（SQL 白名单 + mode=ro）
  test_providers.py  供应商：默认清单、密钥掩码不外泄、三态保存（空/掩码/移除）、模型增删、单选生效、非法输入拦截
  test_compact.py    上下文：手动压缩边界与日志保留、分层裁剪、运行时上下文（时间/git）、AGENTS.md 装箱、占用明细求和、截断续写与溢出识别
  conftest.py        测试隔离：sqlite 与 workspace 指向临时目录（否则跑测试会往你自己的库里塞 [test] 会话）
  fixtures/          mcp_demo_server.py：MCP 端到端与演示用的示例服务器
Dockerfile / docker-compose.yml
workspace/          默认工作区（分组目录建在它下面）
```

## 关键设计

1. **事件日志是唯一真相**（`app/events.py`）：每轮追加 `turn/start → assistant/start → part/* → tool/* → present → turn/diff → turn/end`，消息由 `derive_messages()` 派生，不再"写一份 messages 再录一份帧"。老 `messages` 表只作为迁移来源与兜底读，启动时无损转成事件（本地 6 个历史会话迁移后消息数逐一核对一致）。
2. **断点续传**：`GET /api/sessions/{id}/events?since=lastSeq`。流被中断时 `finally` 仍会把已收到的部分落库，前端"同步服务端进度"重新挂载即可看到半截回答与已完成的工具调用，而不是重来。
3. **编辑 / 重新生成 = 按主流协议截断**：对齐 AI SDK `ai@7` 的 `sendMessage({text, messageId})` / `regenerate({messageId})` 语义——客户端把 messageId 之后的消息从界面上丢掉，服务端带 `trigger + messageId` 收到请求后，从事件日志里定位该消息所在轮的 `turn/start`，截断日志并重建内核状态（SqliteSaver `delete_thread` + 日志投影重新播种），保证"前端删了、内核也删了"。消息 id 由客户端生成、服务端原样持久化（主流设计），连续编辑/重新生成才找得到锚点。截断前前端弹**覆盖警告**（明确提示会丢失之后的产物记录；工作区文件不删）——主流默认是静默截断靠版本树回退，我们没有版本树，警告是明确要求的特化。首问被编辑时标题同步更新（未被用户手动改过才动）。
4. **工具按渲染意图分发**（`app/tools.py` 的 `TOOL_SPEC` → `GET /api/tools`）：六类意图 `generic/terminal/diff/search/read/web`，前端一套 `ToolCard` 覆盖全部工具，不再"一个工具一个 renderer"，也不再把工具名到中文名的映射硬编码在前端。
5. **上下文不是魔数**：预算、压缩方式（摘要 / 清理旧工具结果 / 关闭）、触发比、保留条数、送摘要上限、落盘阈值与首尾行数，全部来自 `settings_store.py`。`GET /api/settings/schema` 把参数清单（类型/范围/单位/说明）交给前端渲染——后端加参数，设置页自动多一行。`agent.py` 按参数指纹重建 agent（checkpointer 是进程级单例，重建不丢会话）。
6. **三层记忆，可读可改可关**：全局 `data/memory/GLOBAL.md`、组内 `<分组目录>/.c4e/MEMORY.md`、会话备注（`memories` 表）。注入走 `dynamic_prompt`，一轮只拼一次；空层不占位；每层可单独关闭注入。组内记忆每轮结束自动追加一行「时间 · 诉求 → 产出」，不额外调模型、不花 token，也可以手改。
7. **产物双源**：工具通过 `present.declare()` 声明产出（右侧标"本轮产出"），`snapshot.py` 在轮次前后比对目录指纹得到客观改动（标"新建/已修改"）；声明优先于 diff，删除的文件不算产物。`.spill` 与 `.c4e` 都是点目录，不参与快照、不出现在文件树。
7. **分组 = 项目文件夹，且有三条硬语义**：`group_id` 必须存在且会话 `workspace` 必须等于分组目录（启动时自愈，`/api/status` 的 `integrity` 恒为空）；置顶是全局有序集 `pin_order` 而非布尔；归档前查 `running_turns`，正在生成的任务返回 409，必须显式 `force` 才能归档。**默认分组也是平级叶子目录**（`workspace/默认分组`，对齐 dsh `default-workspace` 语义，2026-12-01 修复）：它不再是所有分组的父目录，`/api/files` 的 root 参数只认已注册分组目录，任何分组都翻不到别的分组的文件。
8. **多轮靠 checkpointer**：只传本轮新消息，`thread_id = session_id` 自动恢复历史——全量重传会导致消息重复。
9. **数据层单一 SQLite**：WAL 模式，零外部服务、重启不丢会话。50 人规模单库够用，不做多后端切换——多后端是框架能力，不是产品功能。
10. **权限是执行前的统一判定，不是每个工具里的 if**：`permissions.py` 用 DSH 的三档
    `read-only / workspace-write / danger-full-access` 与 `ask / never` 两种审批策略，
    通过 LangGraph 的 `wrap_tool_call` 中间件拦在工具执行前。拒绝时返回 `ToolMessage`
    而不是抛异常——模型需要知道"为什么没跑成"才能换方案。授权只放行一次
    （`allowed-once`），超时/无人回答一律拒绝（fail-closed），每次询问与决定进事件日志。
11. **命令执行必须是最危险的工具**：`shell_run` 风险等级 2，只读模式直接拒绝；命令先过
    拒绝列表，超时杀进程树，输出截断，环境变量过滤掉含 KEY/TOKEN/SECRET 的项——
    `env` 不该把凭据打给模型。
12. **搜索是"来源"而不是"一段摘要"**：`web_search` 返回 `{title,url,snippet,publishedAt}`，
    UI 和工具卡渲染同一份来源；`web_fetch` 在解析域名后拒绝私有/环回地址，重定向逐跳复检，
    限制响应体大小。本地搜索覆盖任务标题、消息正文、分组文件内容——前端过滤只能搜标题，
    那是最没用的搜索。
13. **容器化是主流基线**：多阶段构建，Node 只在构建阶段出现；运行时非 root，SQLite 的
    `.db/-wal/-shm` 同一个命名卷，工作区单独 bind mount，不引入额外服务。
14. **MCP 客户端（`app/mcp.py` / `app/mcp_tools.py`）**：stdio 子进程与 HTTP 远程两种
    transport，官方 `mcp` 2.x SDK。服务器配置存 `mcp.servers`（JSON 数组），握手失败的
    服务器只让自己 `error`、stderr 落 `data/mcp/<name>.log`，不影响其他服务器。工具平铺为
    `mcp__<server>__<tool>`（对齐 Claude Code 命名空间），`inputSchema → pydantic` 动态建模，
    模型看到真实参数。工具异步连上后 MCP generation 自增 → agent 按指纹自动重建；MCP 工具
    默认风险 2（每次审批），配置里可写 `"risk": 1`。同步 LangGraph ↔ 异步 MCP 用一条常驻
    事件循环线程桥接，调用超时即取消。
15. **子智能体（`app/subagent.py` + `app/agents_store.py`）**：代理定义是
    `data/agents/*.md` 或 `<分组>/.c4e/agents/*.md`（frontmatter 字段对齐 ZCode 的
    `subagent-profile-parser`：name/description/tools/disallowedTools/model/maxTurns/color，
    正文是系统提示词），设置页「子智能体」直接增删改，也可以拿编辑器改文件。`task` 工具把
    独立任务整体交给子代理（内置 general-purpose 全工具 / explore 只读，都拿不到 task 本身，防递归），独立 thread 落同一个 checkpointer，
    只把最终报告回给主对话；子代理的每次工具调用同样过权限守卫。执行期间的实时轨迹通过
    AI SDK 自定义 data part（`data-subagent`，同一 id 反复发全量快照）推进 SSE，前端
    `SubagentPanel` 渲染步骤与报告；事件日志新增 `part/data`，刷新后面板从日志重建。
16. **富文本与文件预览**：助手与用户消息统一走 streamdown（KaTeX CSS、Mermaid、代码高亮
    自带），`globals.css` 用 `@source` 扫描 `node_modules/streamdown`——Tailwind v4 不扫
    `node_modules`，不写这条，代码块着色/列表圆点/表格边框全部缺失。文件浮窗按类型分发：
    图片/音视频/PDF/HTML(sandbox iframe)/SVG/Markdown/CSV(表格)/JSON，二进制给下载；
    大文件走 `/api/files/raw`（`CSP: sandbox`、嗅探防护、可选附件下载头）。
17. **检查点/回滚 = 消息与文件同刀**（`app/checkpoints.py`）：对照 ZCode gitCheckpointService +
    rewind、dsh session-checkpoint-policy。每轮执行前把工作区快照成 zip（`data/checkpoints/<会话>/<轮>.zip`，
    排除 `.git/.venv/node_modules/.c4e/.spill` 等，保留最近 30 份），回滚端点三件事同做：文件还原成
    轮前状态 + 日志从该轮截断 + 内核重建——只回文件不回日志，模型下轮还会按旧认知继续写；只回日志不回
    文件，文件系统与对话记录就分叉。ZCode 用 git 做快照，我们不要求工作区是 git 仓库。用户消息本身
    保留（"回到发送前"语义），可编辑重发。
18. **Skills 走 metadata-first**（`app/skills.py`）：对照 dsh packages/skill 与 ZCode skillsService——
    技能 = 目录 + SKILL.md（frontmatter name/description），单层发现，工作区 `.c4e/skills` 覆盖全局
    `data/skills`；**只把名字与一句描述注入 system prompt**，全文由模型按需 `load_skill` 加载
    （100KB 上限）。全量注入是 Claude Code 早期踩过的坑。
19. **Plan 模式是权限层的硬边界**（`app/plan.py`）：对照 dsh plan-mode 与 ZCode EnterPlanMode/
    ExitPlanMode。进入后 risk ≥ 1 的工具一律拒绝（白名单也拦，只读调研不受限），`exit_plan_mode`
    走审批流：用户批准才退出并恢复全部工具，超时/拒绝仍是只读（fail-closed）。
20. **Hooks = 生命周期钩子**（`app/hooks.py`）：对照 dsh hook-protocol 与 ZCode hooksService 的
    共性语义——五个事件（SessionStart/UserPromptSubmit/PreToolUse/PostToolUse/Stop），JSON 配置
    两层（全局 `data/hooks.json` + 工作区 `.c4e/hooks.json`，事件追加、根开关 OR），matcher 三态
    （空/`*` 全匹配、纯 `[A-Za-z0-9_|]` 精确或管道、其余正则），输出协议只认 exit 2 阻塞与
    exit 0 的 stdout JSON（permissionDecision allow/deny/ask），失败默认放行（onError=deny
    仅 PreToolUse 收紧）。项目级 hook 按 ZCode 的 trust 语义：digest 审阅批准后才执行，
    声明一变就失效。PreToolUse 在权限守卫里合并（只收紧不放宽，`updatedInput` 只接受原键
    子集），SessionStart/UserPromptSubmit 的 additionalContext 注入本轮系统提示，审计事件
    `hook/invoked`/`hook/result` log-only 不进 UI。设置页「Hooks 钩子」逐条审阅信任。
21. **多模态图片输入 = 工作区文件 + @路径（用户特化，2026-12-01 再次收敛）**（`app/media.py`）：
    主流 dsh 的图片走 composer 附件入口（上传收据 → image part 进消息，`commands.ts` 还带
    inputModalities 准入）；**用户明确要求去掉独立图片附件通道**："所有文件都是进入工作区
    以艾特形式存在。只是图片处理工具，是直接读取和 OCR。"据此实现：

    - 图片和普通文件一样落工作区（粘贴/上传 → magic bytes 验类型 → `.c4e/images/` 按
      sha256 去重），前端只把 `@路径` 插进输入框——**没有图片按钮、没有附件缩略图**；
    - 消息文本里的 `@路径` 指向图片时（`api/main.py` 的 `_extract_image_mentions`，含
      带空格文件名的贪心匹配），服务端按"默认多模态"把图片转 `image_url` 直发模型，
      `part/image` 事件落日志、刷新后派生缩略图；
    - Agent 主动看图走 `read_image` 工具：读取图片 + OCR 提取画面文字（OpenAI-compatible
      的工具结果只收纯文本，所以工具内是 OCR）。

    **两处都是明确偏离主流的特化，面试要讲清楚**。能力判断同样是特化（2026-11-30 用户
    指示）：主流用模型能力元数据白名单且禁止从 modelId 猜能力；用户指出"大部分模型都是
    多模态，通常默认多模态，次选 OCR"——实测证实 `deepseek-chat` 默认直发图片确实能描述
    内容，所以不猜模型名、默认多模态，只有 provider 明确报"不支持图片"时才走 `app/ocr.py`
    的     OCR 降级重试（RapidOCR，纯 Python + ONNX 延迟加载）。可选模型含
    `deepseek-v4.1-flash`（多模态）。

22. **本地账户是身份，不是门槛**（`app/auth.py`，2026-12-01 用户要求"注册和登录都要有"）：
    对照主流——ZCode 有真实 OAuth 账号（`packages/ui/src/hooks/useOAuth.ts`）但**不登录也能
    用本地 Agent**，dsh 完全没有账号，WorkBuddy 登录是为了同步与额度。所以这里把账户做成
    **本地多用户身份**：口令 PBKDF2-HMAC-SHA256 12 万轮 + 每用户随机 salt，存
    `pbkdf2$轮数$salt$hash`（标准库足够，不引 passlib/bcrypt；轮数从串里读，以后可升级）；
    会话令牌 32 字节随机、**只存 SHA-256 摘要**（库被拷走也拿不到可用令牌）、30 天过期、
    每请求校验时滑动续期（7 天内不重复写库）；`HttpOnly` Cookie `c4e_token`，同时接受
    `Authorization: Bearer` 便于脚本调用。`auth.required=false` 是默认值——打开后中间件对
    所有 `/api/*` 返回 401，登录页整页接管；为防止"自己把自己锁在门外"，本机回环地址可以
    `POST /api/auth/unlock` 应急关掉开关（这个端点自身校验来源，且**只能关不能开**）。
    登录失败一律回同一句"账号名或密码不对"，不做账号枚举。

23. **文件查看是可拖动悬浮窗，不是模态框**（`web/components/FloatWindow.tsx`）：
    用户明确要求"可以拖动、可以缩放、不要背景模糊，方便边看窗口边用其他功能"。实现上
    Pointer Events + `window` 级 `pointermove` 监听（**不用** `setPointerCapture`——合成事件/
    无活动指针时它会抛 `InvalidPointerId`，且监听挂在元素上时指针移出即收不到）；位置尺寸按
    视口夹取（至少留 120px 可见，换分辨率不会"窗口跑到屏幕外"）并存 localStorage；双击标题栏
    最大化；**没有遮罩、没有 `backdrop-filter`**，背景始终可交互。工具卡里的文件路径、搜索命中
    的 `path:line`、`files_list/files_glob` 的每一行都可点，走的是与右侧产物完全相同的打开链路。

24. **"极高的自由度"四项，全部标注为特化**（`app/custom_tools.py` / `app/skills.py` /
    `app/workflows.py`，2026-12-01 用户要求"比 DSH 还自由"）：先说清主流——
    dsh 的工具是 **npm 包代码注册**（`packages/core/tool-registry-native`），加个工具要改代码
    重新装包；ZCode 的工具由插件提供，UI 只能看不能改；两家的 skills 都只能读；两家都**没有**
    用户可编排的 workflow。所以下面四项都不是"对齐主流"，是明确授权后的特化：

    - **关掉工具**（`tools.disabled`）：只影响"给模型看的那份工具表"，实现不删——设置可回滚，
      点错了能开回来。前端支持整行点击、键盘 Enter/Space、按分组批量开关。
    - **自定义命令行工具**（`data/tools/*.json`）：名字/描述/参数/命令模板，运行时
      `pydantic.create_model` 动态建模，模型看到的就是普通工具；执行走**同一条 shell 通道**
      （同样的超时、拒绝列表、输出截断），名字加 `custom__` 前缀，风险恒为 2（每次审批）——
      不能因为"用户自己写的"就默认可信。
    - **技能增删改**（`<root>/<slug>/SKILL.md`）：技能发现仍是主流的 metadata-first，
      但写入/改名/删除是新增能力；改名 = 新目录 + 删旧目录，不留两份。
    - **工作流串行流水线**（`data/workflows/*.json`）：每步一个子代理（独立 thread，不污染
      主对话），`{{input}}` 与 `{{prev}}` 做输入串联；一步失败即停但保留已跑出的结果。
      不做 DAG/并行——那需要可视编排器，没做的部分不假装支持。

    **Loop 的诚实边界**：dsh 的 agent loop 是独立包 `@deepseek-ai/dsh-agent-loop`，由
    `bundle/base` 装配，所以它能"换 loop"；本项目的内核是单体的（LangGraph + `create_agent`），
    换 loop 等于换内核，不是配置项。因此设置页「内核与循环」只给**可配的循环策略**
    （`agent.maxSteps` 10–500 → `recursion_limit`），并写明"换 Loop 需要改内核"，
    不给一个点了没用的假开关。

25. **知识图谱走"受控查询"而不是向量 RAG**（`app/graph.py` + `scripts/import_graph.py`）：
    TruthCross 是把 Fenton / 类 Fenton 催化降解文献抽成的一张图——**46,289 节点 / 100,888 边 /
    30 种节点标签 / 30 种关系**（Paper → Catalyst → Experiment → VariableExperiment → Curve，
    外加 Contradiction 记录"论文结论与自身数据矛盾"）。主流让智能体查图谱有两条路：
    ① 跑 Neo4j + 官方 `mcp-neo4j-cypher` 让模型写 Cypher；② 数据落进手边的库、给一组受控工具
    （官方 `mcp-server-sqlite` 的"列库 → 描述表 → 只读查询"就是这个形态）。本项目是
    **单机零外部服务**的定位，走 ②，但保留 ① 的能力等价物：`graph_query` 只放行 SELECT，
    表就是 `nodes / edges` 两张，模型想写 Cypher 时写等价 SQL 即可。

    五个只读工具（`graph_schema` / `graph_search` / `graph_node` / `graph_neighbors` /
    `graph_query`），风险等级 0——只读模式下也能查，科研场景里"查文献图谱"本来就该随时可用。
    三个刻意为之的设计：

    - **schema 先行**：业务键长这样 `05_Khovanets(e)::C1`，模型不可能猜出来。所以
      `graph_schema` 返回标签/关系/代表属性 + 一段"先搜再查"的流程，`graph_search` 同时匹配
      `name` 与 `key`（模型经常直接给 `paper_id`）。
    - **同名聚合**：`Fe3O4` 这一个名字对应 384 个 Catalyst 节点，逐个列给模型是纯噪声。
      搜索按 `(label, name)` 分组，一行给一个代表 key + `×N 个同名节点`，顶部再给按标签的分布。
    - **体积控制**：Catalyst 有 113 个属性（73 个非空）。`graph_node` 按预算填正文，
      超出的部分**只列字段名**并给出 `json_extract` 写法——模型知道"还有什么"，又不会被 5KB
      属性撑爆上下文。单次返回上限 6KB。

    **GraphRAG 为什么没做**：微软那条路是"LLM 预先把社区写成摘要 + embedding 检索"，
    适合没有明确 schema 的文本堆。这张图是强 schema 的，结构性问题（"哪些催化剂同时含 Fe 和 Cu
    且在 pH=3 下去除率 >90%"）向量近邻答不了；让模型写查询更准、更便宜、可解释。
    这也与项目既有结论一致：dsh / ZCode 源码里都没有 embedding 向量检索。

    数据不进仓库（97MB）：`data/` 整体在 `.gitignore` 里，仓库只提交导入器。复现方式：
    `python scripts/import_graph.py --src <graph_export 目录>`，3.8 秒建好库；
    `--check` 只统计不写盘。库以 `mode=ro` 打开——白名单是"不让人误写"，只读打开是
    "写不进去"，两层都在。

26. **主题是"明暗 × 强调色"两个维度**（`web/components/settings.ts` + `globals.css`，用户特化）：
    用户要求"参考旧项目 C4EAI 丰富主题色，现在只有两个太单调"。主流只有明暗两档（ZCode 用
    `.dark` 类、dsh 没有主题），"可选色相"是 VS Code / GitHub 那一类产品的做法，所以这是特化。
    做成两个正交维度而不是写死 10 套主题：`data-theme`（light/dark）管底色与文字，
    `data-accent`（黑白 / 翠绿 / 琥珀 / 靛蓝 / 樱花 / 梦境紫 / 晴空）只覆盖
    `primary / brand / icon-blue / input-border-focused` 五个变量——结构和对比度不变，
    CSS 只有 12 条短规则。色值全部取自旧项目 `css/variables.css` 的 `--primary/--secondary`，
    取浅色/深色下各自可读的版本，不是新编色号。唯一连带改底色的例外是**琥珀**：护眼的
    本质就是暖纸底，只换按钮色不叫护眼。主题应用统一走 `applyTheme()`，
    此前 `data-theme` 在 Workspace 与 SettingsPage 里各写两遍，加个维度就得改四处。

27. **上下文管理是"分层淘汰 + 摘要"，不是二选一**（`app/compact.py` + `app/agent.py` 的
    `_prune_stage`，2026-12-01 对照 dsh `packages/compaction/*` 与 ZCode `compact-microcompact` 重做）：
    原来 `summary` 与 `clear` 是 `elif` 互斥——选了摘要就永远不裁旧工具结果，一次长任务攒下
    十几个大输出，摘要器要一口气吞下去（贵、且摘要质量掉）。现在是叠加的两级：到
    `ctx.budget × ctx.pruneAt` 先裁历史里超预算的工具结果（头 + `middle pruned` + 尾，完全不调
    模型），压力还在再走摘要。**关键实现细节**：框架的 `ContextEditingMiddleware` 只在请求上
    deepcopy 裁剪、不写回 state，而 `SummarizationMiddleware` 数的是 state 里的消息——简单串联
    两个中间件时，裁剪对摘要判断毫无影响。所以裁剪必须自己写成 `before_model` 并 `RemoveMessage`
    回写状态；钩子按注册顺序串成独立节点（已核 `langchain.agents.factory` 源码），先裁后摘要的
    次序由注册顺序保证。开关 `ctx.prune` 关掉就退回"一步到位的摘要"，行为与旧版一致。

28. **压缩是显式动作，且留下可查的记录**（`POST /api/sessions/{id}/compact`）：
    dsh / Claude Code / ZCode 的 `/compact` 是 CLI 形态，我们是 Web GUI，直接抄斜杠命令别扭——
    GUI 的等价物是页脚上下文气泡里的「立即压缩」（设置页「上下文与压缩」也有入口）。压缩
    产出 `compaction` 事件进日志，界面能报「压掉 N 条、省 X tokens」。**被压掉的原文不删**：
    事件日志仍是唯一真相，`compact.effective()` 只是在投影里把边界之前替换成摘要，所以
    `tokens`（压缩后）与 `rawTokens`（全量）并列显示，用户能看出省了多少，也能回放原文。
    并发保护：同一会话在跑或已在压缩中一律 409，不排队、不重复发模型调用。

29. **模型需要知道"现在几点、在哪个目录"**（`app/env_context.py` / `app/instructions.py`，
    2026-12-01 对照 dsh `time-context` / `agent-instructions` 与 ZCode `ContextSource`）：
    这两条是此前最明显的空白——系统提示里没有任何时间，问"今天几号""最近三个月"只能靠训练
    数据猜；`cwd` 只传给工具、不进提示，模型得先 `ls`/`find` 探路白绕两三步。现在每轮注入
    运行时上下文：本地时间 + 时区 + 星期、距上条消息的间隔、当前分组与工作目录、git 分支与
    未提交改动概况。刷新有最小间隔，避免每步都变导致 provider 侧前缀缓存全部失效。
    `AGENTS.md` 按主流做法**向上链式发现**（项目级 + 用户级，从工作目录走到根，嵌套文件也收），
    按字节预算装箱：**先保证最具体的那份、宽泛的放不下就整个跳过**（与 dsh 的"先丢宽泛、
    截断最具体"同一策略）。文件指纹用 mtime+size，改完下一轮自动生效，不用重启。

30. **占用要按类别分开看**（`app/context.py` 的 `breakdown`）：只给一个总数，用户看到 60%
    也不知道该压哪儿——工具输出堆的和历史对话太长，处理方式完全不同。明细分系统提示 / 约定
    文件 / 记忆 / 对话文本 / 工具结果五类，`breakdown_total()` 求和即"模型本轮实际输入"。
    这里刻意保留两个口径并都在界面上写明：`tokens` 是**会话消息**（压缩能动的部分，框架
    中间件数的就是它），`totalTokens` 是**模型实际输入**（会话 + 系统提示 + 约定 + 记忆）。
    一开始两处各算一遍，同一张卡片里出现"占用条 28、明细一千"的自相矛盾读数，现在统一由
    `breakdown_total()` 出口，并有测试钉住 `total == 各项之和`。

31. **两类"可恢复故障"必须接住，不能让用户看见原始报错**（`app/provider_errors.py`，
    2026-12-01 对照 ZCode `output-token-continuation` / `reactive-compact`）：
    - **输出被截断**（`finish_reason == "length"`）：这不是错误，请求成功返回、只是被
      `max_tokens` 掐了。我们原来当正常结束，用户看到的是"话说一半没了"。现在
      `ContinueOnTruncation` 走 `after_model` + `@hook_config(can_jump_to=["model"])`
      把控制流打回模型节点，追一条带标记的"接着写"指令，最多 N 次（`ctx.continueMax`，
      0 关闭）。带 `tool_calls` 的截断不续写——参数 JSON 断了再"接着说"，模型会复述半个
      JSON，把状态搞得更乱。
    - **上下文超窗口**：各家报错文案完全不同（`context_length_exceeded` /
      `maximum context length` / `prompt is too long` / vLLM 又一套），特征串集中维护；
      命中后先 `compact.summarize_now()` 压一次再重试一次，压完还超就如实报原因
      （"单条消息本身超窗口，再试没意义"）。`ctx.overflowRetry` 可关。
    - **一个必须记住的坑**：LangGraph 把节点丢进 `ThreadPoolExecutor`，而且每次调用可能
      换线程（实测 `ThreadPoolExecutor-1_1` → `-1_7`）。所以节点里用 `ContextVar` 或
      `threading.local` 置的标记**都传不到调用方**——第一版标记置了，SSE 的 `finally`
      读到的还是 `False`，提示静默丢失。现在由 `stream_events`（在调用方线程里被消费）
      记录最后一次 `finish_reason`，"续写用尽仍是截断"的提示才真的能发出去。

32. **右缘标尺按"相对位置"摆，不是居中一簇**（`ChatOutline.tsx`，2026-12-01 修）：
    原来的实现是 `justify-content: center` 的一列短横线——两轮对话时几个横线悬在正文
    中间，既压字，位置也不携带任何信息（第 2 轮的标尺和第 40 轮长得一样）。现在每条
    横线的 `top` 由该轮消息在全文中的相对位置算出（`rect 差值 + scrollTop` 除以
    `scrollHeight`），标尺就是一张缩略图：横线在哪，这一轮就在哪；当前轮高亮，点哪条
    滚到哪条。重算走 rAF 合并且挂 `ResizeObserver`——流式输出时内容高度一直在变，
    只监听 scroll 会漏。位置夹在 1%–99%，贴边的横线不会被圆角容器切掉半个。

33. **左侧栏哪些入口进主界面，交给用户自己定（这是特化，不是主流）**
    （`settingsNav.ts` + 设置「侧边栏」，2026-12-01 用户要求）：WorkBuddy / ZCode 的侧栏
    是写死的几项，不给改。我们的左侧栏除了「新建任务 / 搜索」两个固定入口，其余全部来自
    `navPinned: string[]`——在设置里勾选、上下移动排序，点一下直达对应设置页。**明确标注
    为特化**：主流不做这件事，做它是因为这个产品的栏目比主流多（子智能体、工作流、Hooks…），
    固定排布必然有一半人找不到自己的常用项。实现走主流那套"设置存服务端 + 广播即时生效"：
    `navPinned` 写进 `settings` 表（不在运行时参数 SCHEMA 里，走 `db.save_settings` 原样保存），
    改完 `c4e-settings-changed` 事件广播，左侧栏立即重排、不用刷新。
    另外两条小决定：**「记忆」不再单独开右侧面板**，和别的入口一样进设置（同一份三层记忆
    编辑器，两套界面改一半还得换地方）；**左下角账户不再弹二级菜单**，点一下直接进大登录页
    （菜单只有三项，而登录/资料本来就是完整表单页），退出登录挪到个人资料页里。

34. **共享资料库是文件夹树，不是扁平集合**（`app/library.py`，搬自老项目 C4EAI 的
    `folder_tree.py`——**"老项目 ≥ 主流"的判定，不是自创**）：Open WebUI Knowledge、
    Dify 数据集这类主流知识库全是扁平 collection，条目一多只能靠搜索硬捞。老项目参考
    WeKnora 的 wiki_folders：邻接表（parent_id）是唯一真相、path/depth 是写入时重算的
    缓存、**每层手写 intro 供 LLM 推理导航**（给模型的 `tree_text` 缩进版里直接带简介），
    加上防环移动、同层重名、深度上限 5、删除永不连带条目（move_up 上移 / cascade 移到根）。
    条目走 SQLite（本项目惯例，替代老项目的 JSON 文件）；老项目的「parse 自动解析附件」
    不搬——本项目没有文档解析管线，条目本身就是文字。四个工具 `library_tree / search /
    read / manage`，有条目时系统提示注入树形导航段（与图谱注入同套路，空库不注入）。
    HTTP 端点 `GET/PUT/DELETE /api/library*` 供后续界面用。

35. **XWiki 客户端整体搬运，不重写**（`app/xwiki.py`，源自老项目 `xwiki_tools.py`）：
    里面全是踩坑实测——Solr 索引空 → 检索必须走 XWQL 直查、中文空间名转义反斜杠是
    字面点、XWQL 只有 LIKE 没有分词 → 中文长句拆词/相邻 2-gram 做 OR 召回再抓正文
    本地打分、填充词剔除防噪声。重写必丢这些经验，只把 async httpx 改成 sync（本项目
    工具链路同步），配置从硬编码改为 设置 → XWiki（密码只存本机 SQLite，留空回退
    环境变量 `XWIKI_PASS`）。两个工具 `wiki_read / wiki_write`（read 1 分 / write 2 分走审批）。

36. **远程访问 = frp 出站隧道**（`app/tunnel.py`，搬自老项目 `tunnel.py`）：自托管远程
    访问主流三派里，Tailscale 要装 App、Cloudflare Tunnel 国内延迟高、frp 出站隧道
    （手机 → 服务器固定地址 → frps → 本机 frpc 连出 → 本机服务）在有 frps 服务器时
    是国内自托管最普及的正解，且本机不监听 0.0.0.0、不用动防火墙。配置在
    `data/tunnel.json`（gitignore，token 不进 git；接口回传时 token 恒打码），
    frpc.exe 在项目根 `frp/`（也 gitignore，从 frp release 下载）。接口
    `GET/PUT /api/tunnel` + `POST /api/tunnel/start|stop`；pid 文件让任何进程都能问
    真实状态。**安全前提**：开隧道 = 服务暴露到服务器所在网段，先把 设置 → 常规
    「必须登录」打开。

37. **图谱库 = 文档级自动织网，不搬 GraphRAG**（`app/docgraph.py` + `app/docgraph_ingest.py`，
    2026-12-02 与用户逐轮对齐后定案）。痛点是文件夹树的单 parent 装不下交叉归类
    （一篇文章同时属于智能体/深度学习/组会），图谱里归属降级成一条 belongs_to 边。
    三个开源项目源码核对后取各家之长：**A-MEM**（NeurIPS 2025）的笔记-召回-精判-
    待审四步（向量召回 top-8 → LLM 精判 → ≥0.75 自动建边、低置信进待审队列，检索
    用 BM25+语义 0.5/0.5 混合打分）；**llm_wiki**（Karpathy 范式）的 Markdown 感知
    切块（代码块/表格永不切断、重叠对齐句边界）、长文档结构分节+关键词粗筛+Map-Reduce、
    JSON 解析失败修复重试、processing 僵尸清扫、SHA256 幂等入库、图片 VLM 打标
    （≤5 张成本闸）；**GraphRAG** 只取参数（chunk 1200 token/重叠 100）不取骨架——
    它每 chunk 抽实体，200 篇实测 180 万 token，我们每篇 2 次轻调用约 5 万 token，
    且实体级挖掘职责已由 TruthCross 图谱承担。分类走**受控词表**（种子：智能体/
    深度学习/组会/文献/仪器），LLM 只能从词表选，词表外提议进待审——Agent Wiki 的
    教训是幻觉直接入库会复利污染。原文档保持整体不拆（chunk 层留二期，命中挂回父
    文档）。文档节点/词表节点/边/待审四张表存 SQLite（向量存 BLOB，万级以内暴力
    余弦毫秒级，不引专门向量库）；fastembed 不可用自动退化关键词打分，结果如实标注。
    工具 `dgraph_save/search/read/neighbors/manage`；前端「图谱库」视图：force-graph
    力导向画布（UMD 产物经 webpack 打包的 ESM 版不落 DOM，实测后改走 public/vendor
    加载）+ 节点详情卡 + 待审队列页。真实端到端验证：三篇中文文档入库，组会记录
    自动挂上 5 个分类边（多归属正是本设计的目标场景）。

38. **文档树界面复刻 + 检索升级为「递归重叠切块 + 向量」**（`web/components/LibraryView.tsx`
    + `app/library.py` 检索层，2026-12-02）。界面按用户要求"按老代码的形式做，功能基本
    一致"：`database.js` 的交互逐条对应——树骨架（根 = 笔记/文档 → 分组递归 → 条目
    卡片）、按钮下沉到每个分组行（上传/＋条目/加子夹/编辑/移动/删除）、分组行内联
    intro、空夹也显示（可先搭骨架）、条目正文按需取（老项目 65 条 413KB 的教训）。
    差异如实标注：📌引用改为复制剪贴板、上传者/年份筛选不搬（无 owner 列），换成
    混合检索搜索框。检索不再走整条 LIKE：条目写入时用 `split_long_text`（与图谱库
    同一套递归分隔符 + 句边界重叠，块 512 token / 重叠 64，比例对齐 GraphRAG）切块
    入 `library_chunks`，块级向量（fastembed 不可用留空走关键词 2-gram），查询时
    向量召回 + LIKE 字面命中恒 1.0 保底，`mode/via` 如实标注；存量条目检索时惰性
    回填。端点：`GET /api/library/search`、`POST/PATCH/DELETE /api/library/folder`、
    `POST /api/library/upload`（复用图谱库 parse_file，pdf/docx/图片一条管线）。
39. **XWiki 进设置页，悬浮窗 iframe 打开**（`SettingsPage.tsx` xwiki 分区 +
    `FloatWindow`，2026-12-02 用户定）。配置四件套（地址/账号/密码/wiki 名）存本机
    服务端 KV；密码 GET 只回掩码、掩码原样回传 = 不改动（与 providers key_masked
    同思路），前端不落 localStorage。「在悬浮窗打开」用 iframe 嵌 Wiki 页，服务器
    若设 X-Frame-Options 会白屏——「新标签页打开」兜底。
40. **浏览器控制 + 电脑操控（对齐主流 computer use）**（`app/computer.py` +
    tools.py，2026-12-02）。工具形态抄 Anthropic computer use 参考实现：
    **单工具多 action**——`computer`（pyautogui：screenshot/click/type/key/scroll/
    move/wait，坐标基于截图，FAILSAFE 左上角紧急中止）与 `browser`（Playwright
    chromium headless：navigate/click/type/press/screenshot/content/scroll/tabs/
    select_tab/close，async API 跑在后台线程事件循环、对外同步阻塞，与 xwiki.py
    同款思路）。架构约束与 read_image 一致：工具结果只收纯文本，截图落盘
    `.c4e/images/` + RapidOCR 提取画面文字。风险分级：computer=2（与 shell_run
    同级——能动鼠标等于能操作一切）、browser=1（agent 专属实例）。依赖装不上
    时报错可读，不影响其余工具。
41. **主题升级为成套底色**（globals.css accent 段，2026-12-02 用户反馈
    "除了琥珀变色了，其他几乎没变"）。8 个色相全部连带底色（背景/侧栏/面板/
    卡片/边框/文字色温，每套 light+dark），像 VS Code 主题整体换气质；色相值
    取自旧项目 C4EAI（靛蓝=主色 #4361ee 的深夜/淡靛灰、赛博=深青黑）。
    选择器从单色圆点升级为双色色卡（上=底色预览、下=强调色）。mono 保持
    ZCode 原生中性灰作对照基线。
42. **局域网部署**（`scripts/deploy_server.py`，2026-12-02）。一键部署实验室
    服务器 172.24.108.138:8091（8090 被 XWiki 占用）：tar 上传 → uv sync
    --frozen（Python 3.12，系统自带 3.10 不满足 requires-python）→ 重启 +
    @reboot cron + 健康检查。`/c4e/` 标签路径（StaticFiles mount 注意注册序：
    具体路径必须先于 "/"，否则被吞 404）。前端 API 地址改同源推导
    `window.location.origin/api/chat`——部署无需重新构建。凭据走项目根 .env
    （沿用老项目 deploy_cloud.py 约定）。设置页新增「远程访问」分区
    （start/stop/配置编辑，token 掩码回传=不改动）。

## 当前能力边界

已落地：39 个工具 + 意图化工具卡（含 todo_write 任务清单、files_glob、read_image 图片 OCR、后台任务三件套 job_list/output/kill、shell_run 后台参数）、事件日志与派生消息、断点续传、分组/项目文件夹与拖拽换组、
产物双源、三层记忆与全参数上下文配置、**上下文七项（手动压缩、分层裁剪前置、时间+目录+git 运行时注入、AGENTS.md 链式加载、占用明细 breakdown、截断自动续写、撞窗口自动救场）**、权限三档 + 审批 + 审计、命令执行与拒绝列表、
联网搜索（带来源）与安全抓取、全局搜索、定时任务、MCP 客户端（stdio/HTTP + 审批）、
子智能体（task 工具 + 实时面板 + 自定义代理清单：提示词/工具白名单与排除/模型/步数/颜色/用户级与分组级作用域）、
新建任务草稿页（C4E 欢迎页 + 落点分组药丸，发首条消息才落会话）、右缘对话历史标尺、富文本渲染与文件预览、消息复制/编辑/重新生成、消息排队（busy 时提交自动补发）、文件上传（composer 回形针 → @路径引用）、
检查点/回滚（每轮前 zip 快照 + 消息与文件同刀还原）、Skills（工作区+全局两作用域，metadata 进 prompt + load_skill 按需加载）、
Plan 模式（只读硬边界 + exit_plan_mode 需用户批准）、空轮检测提示、Hooks（五事件 + 两层配置 + 项目 hook 信任审批）、
多模态图片输入（magic bytes 校验 + 落盘引用 + 唯一 adapter + 非视觉降级）、
本地账户（PBKDF2 口令 + 摘要令牌 + 可选强制登录 + 本机应急解锁）、
可拖动可缩放的悬浮窗（无背景模糊，工具卡/产物/搜索命中同一打开链路）、
自由度四项（工具开关与分组批量、自定义命令行工具、技能增删改、工作流串行流水线）、
知识图谱查询（TruthCross 46k 节点 / 101k 边，schema + 搜索 + 节点 + 邻居 + 只读 SQL 五个只读工具）、
明暗 × 7 种强调色主题、左侧栏自定义入口（勾选 / 上下排序，点一下直达对应设置页；用户特化）、
共享资料库（文件夹树 + intro 导航，搬自老项目）、XWiki 集成（XWQL 检索 + 页面/附件读写）、
frp 远程访问隧道（手机经服务器固定地址登录，配置打码 + gitignore 隔离）、
全屏设置、桌面端、单镜像部署。

尚未落地（按优先级）：终端 PTY（WebSocket）。
向量索引**明确不做**：dsh / ZCode 源码里都没有 embedding 向量检索（无 sqlite-vec/FAISS/embedding 调用），
主流对历史是 LLM 摘要、对文件是实时 ripgrep、对记忆是 LLM 选文件、对工具结果是落盘占位符——
补向量索引属于特化，没有明确授权不偏离主流。

## 测试

```bash
PYTHONPATH=. uv run --with pytest python -m pytest tests -q      # 205 passed
cd web && npx tsc --noEmit                                        # 0 error
```

覆盖：健康/状态/CORS、会话 CRUD、分组生命周期、事件派生与续传、产物双源、归档 409、
双校验自愈、置顶序、落盘隔离、参数钳制、三层记忆、权限三档边界、白名单不越权、
审批往返与审计、全局搜索（消息 + 文件）、搜索来源截断、SSRF 拒绝、命令拒绝列表与
read-before-edit。

真实模型端到端（本轮）：只读模式下模型调用 `files_write` 被拒（`权限受限：当前是只读模式`，
文件确实没生成）→ 切到工作区写入后同一请求成功 → 完全访问 + 逐次询问下 `shell_run`
弹出授权，允许一次后命令执行、`approval/asked` / `approval/decided` 进事件日志。

图谱端到端（本轮，真实模型 + 46k 节点库）：问"Fe3O4 相关催化剂有多少个、哪个体系实验数最多"，
模型自行走了 `graph_schema` → `graph_search` → `graph_node` / `graph_neighbors` →
`graph_query` ×18 次，最终给出 **三种计数口径**（名称含 Fe3O4 = 384、属性提到 = 640、
经 `HAS_PHASE→Phase(Fe3O4)` 晶相关联 = 434），并列出实验数 Top 催化剂（`Fe3O4/HA` 13 个实验，
key `1-s2.0-S030438941100389X-main::C1`），还主动指出"只按名称统计会漏掉 m-CMC-K"这个口径陷阱。
三个数分别与 `nodes_Catalyst.json` 的 384、Phase 节点的 `catalyst_count=434` 对上。

上下文端到端（2026-12-01，真实模型）：

| 验证项 | 做法 | 实测结果 |
|---|---|---|
| 手动压缩 | 造 14 轮带工具调用的会话（28 条消息 / 4536 tokens），POST `/compact` | 压到「摘要 + 4 条」1205 tokens；路径与 pytest 计数留在摘要里；日志侧仍 28 条可回放 |
| 时间注入 | 问"今天几月几号、星期几、几点" | 答 `2026年12月1日 星期二 14:02`（改之前只能按训练数据猜） |
| AGENTS.md | 分组目录写一条"末尾附 `【约定已生效】`" | 模型答完自动带上标记；测完立即删除，避免污染后续回答 |
| 压缩接口 | 连点 / 会话不存在 / 正在跑 | 409 已在压缩中、404 session not found、409 这一轮还在跑 |
| 占用口径 | 明细 vs 总数 | `breakdown_total()` 求和 = 999（记忆 556 + 系统提示 415 + 对话 19 + 工具 9），与接口 `totalTokens` 一致 |
| 截断自动续写 | 把 `model.maxTokens` 压到 40，让它"从 1 数到 60" | 状态里三次模型调用：`1–20` → `21–37`（`finish=length` 后自动续写，无重复），续写指令带 `[[fw2:continue]]` 标记且不进事件日志（界面不冒气泡） |
| 截断提示 | 同上，`ctx.continueMax=1`（续一次就停） | 事件日志写入 `notice{kind:"output-truncated"}`，文案指明"提高单次输出上限"，而不是让用户猜为什么话没说完 |
