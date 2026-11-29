# fastWork v2

生产级 Agent 全栈实现：**LangGraph 1.x 内核 + FastAPI 后端 + Next.js 16 / AI SDK 7 前端**。

与第一代 fastWork 的区别：第一代是零依赖、手写 ReAct 循环（教学用）；v2 全面换成主流生产框架，框架托管循环，人写的是图和接缝。

## 架构

```
浏览器 (Next.js 16 + React 19 + AI SDK 7)
   │  useChat → DefaultChatTransport → POST /api/chat (UIMessage[])
   ▼
FastAPI  (流式协议翻译层)
   │  stream_mode="messages" → UI Message Stream v1 (SSE)
   ▼
LangGraph create_agent
   │  model + tools + checkpointer + middleware
   ▼
数据层  memory / SQLite / PostgreSQL（改环境变量切换）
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

## 环境变量

复制 `.env.example` 为 `.env`：

| 变量 | 说明 | 默认 |
|---|---|---|
| `FW2_MODEL` | 模型，`deepseek:deepseek-chat` | DeepSeek |
| `FW2_DEEPSEEK_API_KEY` | API key（必填） | 空 |
| `FW2_CHECKPOINTER` | `memory` / `sqlite` / `postgres` | `memory` |
| `FW2_POSTGRES_DSN` | PG 连接串 | 空 |
| `FW2_WORKSPACE` | 文件工具工作根 | `.` |

切到真实数据库（可选，需 Docker）：

```bash
docker compose up -d
# .env 中设置 FW2_CHECKPOINTER=postgres 和 FW2_POSTGRES_DSN
```

## 目录

```
app/
  config.py        pydantic-settings 配置，环境切换
  tools.py         6 个 LangChain @tool 工具
  agent.py         create_agent 工厂 + checkpointer 切换
api/
  main.py          FastAPI 端点 + SSE 流式响应
  stream_protocol.py  LangGraph 事件 → AI SDK 协议翻译
web/
  app/page.tsx     useChat 聊天界面 + 工具轨迹卡片
tests/
  test_protocol.py 协议层单测（直接构造事件流，无模型依赖）
  test_api.py      FastAPI 基础端点测试
```

## 关键设计

1. **协议翻译层**（`api/stream_protocol.py`）：AI SDK 官方允许 Python 自定义后端，只要产出兼容的 SSE 帧。这一层把 LangGraph 的 `(chunk, meta)` 翻译成 `text-delta` / `tool-input-available` / `tool-output-available` 等帧。
2. **多轮靠 checkpointer**：只传本轮新消息，`thread_id = session_id` 自动恢复历史——全量重传会导致消息重复。
3. **工具轨迹可见**：工具调用和结果作为独立协议帧推送，前端渲染成卡片，这是和"纯聊天框"的本质区别。
4. **数据层可切换**：三种 checkpointer 同一接口，本地零依赖起步，生产一键切 PG。

## 测试

```bash
uv run python -c "...内联 runner..."
```

协议层 7 项单测（无模型、无 key 依赖）直接构造 `(chunk, meta)` 事件流，验证帧序列、工具参数累积、工具轨迹、逐块文本、SSE 格式、帧顺序；API 层 3 项测健康/状态/CORS/会话。聊天流式链路用真实 API 手动端到端验证。
