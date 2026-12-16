# C4EAI Agent Project — Full Architecture Reference

> Version: v1.0 | Applies to: current code baseline
> This document describes **how frontend and backend functions call into each other, which functions implement each feature, and how the two sides cooperate**, with flow diagrams.

---

## Contents
1. [Overall architecture](#overall)
2. [Frontend stack and file responsibilities](#frontend)
3. [Backend stack and file responsibilities](#backend)
4. [Frontend–backend communication (complete API table)](#api)
5. [Core flow: conversation (Agent main loop)](#chat)
6. [Attachment upload and parsing](#file)
7. [Image multimodal](#image)
8. [Continue generating (in-place continuation)](#continue)
9. [Stop generating](#stop)
10. [Tool system](#tools)
11. [Graph (Neo4j) query](#graph)
12. [Agent configuration and skills](#config)

---

<a name="overall"></a>
## 1. Overall Architecture

Pure frontend SPA (static HTML/JS/CSS) + a standalone FastAPI backend. The frontend handles interaction and rendering; the backend handles Agent reasoning, file parsing and graph/knowledge-base access.

```mermaid
flowchart TB
    subgraph FRONTEND["Frontend (browser, static)"]
        UI["ui.js / messages.js<br/>render message stream"]
        SEND["graph_rag.js reactAgentLoop<br/>(Agent main engine)"]
        UP["bubbles.js upload attachments"]
        CFG["agent_config.js config panel"]
        SK["state.js global state"]
        LS["localStorage<br/>chat history / branches"]
    end

    subgraph BACKEND["Backend (FastAPI, port 8080)"]
        API["app.py<br/>(all REST /api/... endpoints)"]
        AG["agent/agent.py<br/>stream_agent ①<br/>stream_agent_lc ②<br/>run_agent ③"]
        REG["agent/tools.py<br/>tools_registry<br/>(tool registry)"]
        subgraph TOOLS["tools/ tool implementations"]
            FT["file_tools.py"]
            MT["mineru_tools.py"]
            NT["neo4j_tools.py"]
            LG["local_graph.py"]
            VT["vector_search.py"]
            WT["web_tools.py"]
            ST["skill_tools.py"]
            CS["code_sandbox.py"]
        end
    end

    FRONTEND -- "fetch  /api/agent/stream<br/>(SSE stream)" --> API
    API -- "StreamingResponse" --> AG
    AG -- "call tools" --> REG
    REG --> TOOLS

    LS -- "read history (frontend side)" --> FRONTEND
```

**Data-flow overview (one complete conversation)**:

```mermaid
sequenceDiagram
    participant U as User
    participant M as messages.js
    participant G as graph_rag.js
    participant A as app.py
    participant X as agent.py
    participant T as tools

    U->>M: type text / upload attachment, click send
    M->>M: build message + attachments (file_id / images)
    M->>G: reactAgentLoop(input, {file_ids, images})
    G->>A: POST /api/agent/stream (SSE)
    A->>X: stream_agent(...) streaming generation
    X-->>T: call tools when needed (web/file/graph/mineru)
    T-->>X: tool results
    X-->>A: reasoning / tool / token / final events
    A-->>G: SSE stream (event by event)
    G-->>M: render reasoning panel + body text
    G->>G: on completion save currentBranch.messages + localStorage
```

Back to [Contents](#contents)

---

<a name="frontend"></a>
## 2. Frontend Stack and File Responsibilities

| File | Role | Core functions |
|---|---|---|
| `state.js` | Global state (settings/models/branches/agentConfig) | `state` object, `saveBranches()`, `loadBranches()` |
| `dom.js` | DOM element references + button state | `sendBtn`, `updateSendButtonState()`, element consts |
| `settings.js` | Model/provider configuration | `rebuildModelConfig()`, `getModelBaseUrl()` |
| `api.js` | API / history / continuation / stop entry points | `init()`, `createNewConversation()`, `continueGeneration()`, `stopGeneration()` |
| `messages.js` | Message rendering + sending + attachments | `sendMessage()`, `createMessageElement()`, `addMessage()`, `editMessage()`, `removeAttachmentFromMessage()`, `formatMessage()`, `getRecentMessagesForContext()` |
| `editing.js` | Inline edit popover | `floatingEditor`, `updateMessageElContent()` |
| `formatting.js` | markdown → HTML rendering | `formatMessage()` (image preprocessing) |
| `graph_rag.js` | **Agent main engine** | `reactAgentLoop()` |
| `bubbles.js` | Upload panel | `_autoProcessAttachment()`, `addPendingAttachment()` |
| `bubble_actions.js` | Local file text extraction (OCR only) | `extractTextFromFile()`, `fileToBase64()`, `imageToTextOCR()` |
| `image_tools.js` | Inline image editing | `attachInline()`, `uploadBlob()` |
| `sidebar.js` | Sidebar / branches / notes | `renderMessages()`, note CRUD |
| `branching.js` | Branch management / settings loading | conversation branch logic |
| `agent_config.js` | Agent configuration panel | `initAgentConfigPanel()`, tool-toggle read/write |
| `provider.js` | Provider selection | provider switching |
| `tools.js` | Token counter | `updateTokenDisplay()` |
| `database.js` | Local vector / knowledge retrieval | `updateTokenDisplay`, etc. |
| `skill_system.js` | Skill management | skill loading |
| `agent_tools.js` | Tool result handling | tool display helpers |
| `ui.js` | UI rendering / buttons | `renderMessages()`, `updateSendButtonState()` |
| `utils.js` | Common utilities | formatting / dates, etc. |

Back to [Contents](#contents)

---

<a name="backend"></a>
## 3. Backend Stack and File Responsibilities

| File | Role | Core functions / endpoints |
|---|---|---|
| `app.py` | **FastAPI application + all REST endpoints** | see [complete API table](#api) |
| `agent/agent.py` | **Three Agent engines + system prompt + stop token** | `stream_agent` (custom) / `stream_agent_lc` (langchain) / `run_agent` / `_build_system_prompt` / `_build_context` / `cancel_active_generation` |
| `agent/tools.py` | **Tool registry** (wraps backend functions into LLM-callable tools) | `tools_registry`, `_make_async_tool` |
| `tools/file_tools.py` | File upload/parse/read, image base64 | `upload_file` (pdf/docx/xlsx/pptx/odt/image parsing), `read_file` (file_id aware), `image_to_base64`, `get_file_text`, `delete_upload`, note CRUD |
| `tools/mineru_tools.py` | MinerU v4 batch PDF → Markdown | `parse_pdfs`, `load_token`, `save_token` |
| `tools/neo4j_tools.py` | Neo4j graph | `Neo4jClient`, `connect`, `schema`, `cypher` |
| `tools/local_graph.py` | Bundled offline graph (SQLite) | `ensure_graph`, `schema_text`, `search_nodes`, `node_detail`, `neighbors`, `read_query` |
| `tools/vector_search.py` | History / knowledge-base vector retrieval | `search_history`, `search_knowledge` |
| `tools/web_tools.py` | Web search / extraction | `web_search`, `web_extract` |
| `tools/skill_tools.py` | Skill read / write | `skill_list`, `skill_view`, `skill_write` |
| `tools/code_sandbox.py` | Python code execution | `run_python` (Pyodide / subprocess) |

Back to [Contents](#contents)

---

<a name="api"></a>
## 4. Frontend–Backend Communication (Complete API Table)

> Frontend calls use `fetch(BACKEND_API_URL + path, ...)`. `BACKEND_API_URL` is defined in `graph_rag.js`, normally `http://127.0.0.1:8080`.

```mermaid
flowchart LR
    FE["Frontend js/*.js (fetch)"] --HTTP--> API["app.py"]

    API --> H["GET /api/health"]
    API --> N["/api/neo4j/connect · disconnect"]
    API --> MM["GET/POST /api/config/mineru"]
    API --> T["/api/tool/schema·cypher·search·fetch·skill-list·skill-view·code·read-file·write-file·list-files"]
    API --> F["/api/file/upload·delete·text·{file_id}·{id}/open·{id}/raw·{id}/open-location"]
    API --> NT["/api/notes · notes/move"]
    API --> S["/api/search/history · knowledge"]
    API --> AG["POST /api/agent/run (non-streaming)"]
    API --> AS["POST /api/agent/stream (SSE stream, main path)"]
```

| Endpoint | Method | Frontend caller | Purpose |
|---|---|---|---|
| `/api/health` | GET | startup check | health check |
| `/api/neo4j/connect` | POST | config panel | connect to graph |
| `/api/neo4j/disconnect` | POST | config panel | disconnect graph |
| `/api/config/mineru` | GET/POST | `agent_config.js` | read/write MinerU token |
| `/api/tool/schema/*` | POST | `agent_tools.js` | direct graph schema call |
| `/api/tool/cypher` | POST | graph query | execute Cypher |
| `/api/tool/search` | POST | knowledge retrieval | search knowledge base |
| `/api/tool/fetch` | POST | web fetch | fetch a web page |
| `/api/tool/code` | POST | run_code | execute code |
| `/api/tool/read-file` | POST | read_file | read a file |
| `/api/file/upload` | POST | `bubbles.js` | upload → file_id |
| `/api/file/delete` | POST | `messages.js` | delete attachment |
| `/api/file/{file_id}` | GET | attachment preview | fetch file bytes |
| `/api/file/{file_id}/raw` | GET | download original | fetch raw bytes |
| `/api/notes*` | various | `sidebar.js` | note CRUD |
| `/api/search/history` | POST | agent | search history |
| `/api/agent/run` | POST | (fallback) | one-shot non-streaming |
| `/api/agent/stream` | POST | **`reactAgentLoop`** | **SSE streaming Agent (main path)** |

Back to [Contents](#contents)

---

<a name="chat"></a>
## 5. Core Flow: Conversation (Agent Main Loop)

**Frontend**: `messages.js:sendMessage()` → `graph_rag.js:reactAgentLoop()` → SSE stream → render.

**Backend**: `app.py:/api/agent/stream` → `stream_agent` (custom) or `stream_agent_lc` (langchain) → LLM + tool loop → event stream.

```mermaid
sequenceDiagram
    participant U as User
    participant Msg as messages.js sendMessage
    participant Gr as graph_rag.js reactAgentLoop
    participant As as app.py /api/agent/stream
    participant Ax as agent.py (stream_agent / stream_agent_lc)
    participant Ll as LLM

    U->>Msg: type + click send
    Msg->>Msg: process attachments → att.file_id / images / OCR text
    Msg->>Gr: reactAgentLoop(fullMessage, {images, fileIds})
    Gr->>Gr: build requestBody (input/history/file_ids/images/tools/skills/engine/max_rounds)
    Gr->>As: fetch POST /api/agent/stream (SSE)
    As->>Ax: create generation task (engine decides which)
    loop tool ReAct loop (max_rounds)
        Ax->>Ll: send messages + tools (OpenAI-compatible)
        Ll-->>Ax: return tool_calls or body text
        alt has tool calls
            Ax->>As/tools: execute tool (web/file/graph/mineru)
            As-->>Ax: tool result
            Ax->>Ll: ask next round
        else direct body text
            Ax-->>As: reasoning / tool / token / final events
        end
    end
    As-->>Gr: SSE data: {...}
    Gr->>Gr: process events → reasoning panel / body / text
    Gr->>Msg: on completion save message + localStorage
```

**Request body fields (built by `reactAgentLoop`, see `graph_rag.js`)**:
```jsonc
{
  input: "user text + attachment markers",
  history: [...],             // frontend history (kept complete on continuation)
  enabled_tools: [...],       // selected tools
  loaded_skills: [...],
  neo4j_config: {...},
  model: { model, api_key, base_url, temperature },
  context_length: 10,
  branch_id: "...",
  permission_mode: "safe|ask|full",
  engine: "custom|langchain", // choose engine ① or ②
  max_rounds: 8,
  file_ids: [...],            // attachment ids
  images: [...]               // base64 images (multimodal)
}
```

Back to [Contents](#contents)

---

<a name="file"></a>
## 6. Attachment Upload and Parsing (Hermes style: store only file_id)

Files are **parsed entirely on the backend**; the frontend stores only `file_id` in the message (not the content). The first upload parses automatically; later turns are injected by the backend via file_id.

```mermaid
flowchart TD
    A[User selects file] --> B[bubbles.js addPendingAttachment]
    B --> C[bubbles.js _autoProcessAttachment]
    C --> D["POST /api/file/upload (FormData)"]
    D --> E[file_tools.py upload_file]
    E --> E1["parse by type: fitz/pdf · docx · openpyxl/xlsx · xlrd/xls · pptx · odt"]
    E --> E2["store original uploads/{file_id}/{name}"]
    E --> E3["store parsed text uploads/{file_id}/text.txt"]
    E --> E4[return file_id]
    D --> F[messages.js: message.attachments stores file_id]
    F --> G["reactAgentLoop → request carries file_ids"]
    G --> H[backend agent iterates file_ids]
    H --> H1["document → read text.txt, inject full text into user_input"]
    H --> H2["image → image_to_base64 → multimodal"]
```

**Frontend key point**: after `_autoProcessAttachment()` (`bubbles.js`) uploads, only `file_id` is retained for the attachment text (PDF/Office are not extracted locally; **only image OCR stays on the frontend**).

**Backend key point**: `upload_file()` (`file_tools.py`) dispatches a parser by extension and produces `text.txt`.

| Type | Parser library | text.txt content |
|---|---|---|
| `.pdf` | fitz | full text |
| `.docx` | python-docx | paragraph text |
| `.xlsx` | openpyxl | table text |
| `.xls` | xlrd (newly installed) | table text |
| `.pptx` | python-pptx | slide text |
| `.odt` | zip+xml | paragraphs |
| `.txt/.md/.csv/json` | utf-8 | full text |
| `.doc` | — | prompt to convert to docx |
| image | image_to_base64 | placeholder + multimodal |

Back to [Contents](#contents)

---

<a name="image"></a>
## 7. Image Multimodal

```mermaid
sequenceDiagram
    U->>B: bubbles.js upload image
    B->>F: POST /api/file/upload → file_id
    B->>M: messages.js records image file_id (or OCR text)
    M->>G: reactAgentLoop(fullMessage,{images/file_ids})
    G->>AG: /api/agent/stream file_ids=[image id]
    AG->>AG: iterate file_ids → image_to_base64 → image_url multimodal
    AG->>LLM: messages contain [text, image_url(base64)]
    LLM-->>U: image-aware answer
```

- **Multimodal mode**: image file_id → backend `image_to_base64()` → `image_url` inserted into the user message (Qwen supports multimodal).
- **OCR mode (the only frontend exception)**: `bubble_actions.js:imageToTextOCR()` (Tesseract on the frontend) extracts text into the input.
- For later reading of a historical image, the agent calls `read_file({file_id})` → the backend returns base64.

Back to [Contents](#contents)

---

<a name="continue"></a>
## 8. Continue Generating (In-Place Continuation)

Clicking "Continue generating" next to an assistant message continues within the same message box; the reasoning trace stays in the same box too.

```mermaid
sequenceDiagram
    U->>Msg: click "Continue generating" (assistant message)
    Msg->>Msg: continueGeneration(messageId)
    Msg->>Msg: collect file_ids for this and earlier messages
    Msg->>G: reactAgentLoop(continuation prompt, {mergeInto:messageId, skipLastHistory:false})
    G->>G: history kept complete (last entry not sliced off)
    G->>AG: /api/agent/stream (normal SSE, shown in a temporary box)
    AG-->>G: streaming continuation body / reasoning
    G->>G: on completion merge answer into target message content + reasoningSteps
    G->>G: renderMessages() re-render → original box shows [original + continuation + reasoning]
    Note over G: no new persisted message → same box
```

- `continueGeneration()` (`api.js`) calls `reactAgentLoop` with `mergeInto: messageId` + `skipLastHistory: false`.
- `reactAgentLoop` (`graph_rag.js`), when `mergeInto` is set, merges `content` and `reasoningSteps` into the target message, then calls `renderMessages()`.

Back to [Contents](#contents)

---

<a name="stop"></a>
## 9. Stop Generating

```mermaid
flowchart LR
    A[On send, reactAgentLoop sets isGenerating=true<br/>sendBtn becomes ■] --> B[User clicks ■]
    B --> C[api.js stopGeneration]
    C --> D["state.abortController.abort() (frontend disconnect)"]
    D --> E[backend agent_stream watchdog detects disconnect]
    E --> F[agent.py cancel_active_generation sets stop token]
    F --> G[stream_agent/stream_agent_lc yield stopped at checkpoints and return]
    G --> H[frontend shows Stopped]
```

Frontend: `reactAgentLoop` sets `state.isGenerating=true; sendBtn=■` at start; `stopGeneration()` (`api.js`) aborts.
Backend: `app.py` `agent_stream` starts a watchdog (polls `request.is_disconnected()` every 0.4s) → `cancel_active_generation()`; `agent.py` checks `generation_cancelled()` in loops/streams.

Back to [Contents](#contents)

---

<a name="tools"></a>
## 10. Tool System

Registered on the backend in `agent/tools.py` as `tools_registry`; the frontend selects tools in the `agent_config.js` config panel and sends `enabledTools` to the backend, which filters by `enabled_tools` and gives the tool schemas to the LLM.

| Tool | Frontend toggle id | Backend implementation | Purpose |
|---|---|---|---|
| `graph_query` | — | `neo4j_tools` | single graph-query entry (action=schema / cypher / search) |
| `graph_local` | — | `local_graph` | offline bundled graph (action=schema / search / node / neighbors / sql), no network or Neo4j needed |
| `skill_list` | tool-skill-list | `skill_tools` | list skills |
| `skill_view` | tool-skill-view | `skill_tools` | read a skill |
| `web_search` | tool-web-search | `web_tools` | web search |
| `web_extract` | tool-web-extract | `web_tools` | fetch a web page |
| `todo` | tool-todo | built-in | task list |
| `conversation_notes` | tool-notes | `file_tools` (notes) | conversation notes |
| `run_code` | tool-run-code | `code_sandbox` | execute Python |
| `read_file` | tool-read-file | `file_tools` | read file/attachment/image base64 |
| `write_file` | tool-write-file | `file_tools` | write a file |
| `list_files` | tool-list-files | `file_tools` | list a directory |
| `skill_write` | tool-skill-write | `skill_tools` | self-modify skills |
| `search_history` | tool-search-history | `vector_search` | search history |
| `search_knowledge` | tool-search-knowledge | `vector_search` | search knowledge base |
| `mineru_parse` | tool-mineru | `mineru_tools` | PDF → Markdown |

**Propagation**: frontend toggle → localStorage (`agentConfig.enabledTools`) → sent as `enabled_tools` → `agent.py` filters `tools_registry` → OpenAI tools schema generated → LLM issues a call → `_make_async_tool` wraps the execution → result returns to the LLM.

```mermaid
flowchart LR
    C[agent_config.js toggle] --> LS[(localStorage)]
    LS --> G[graph_rag.js request enabled_tools]
    G --> A["app.py → agent.py"]
    A --> R[tools.py tools_registry filtered]
    R --> S[generate tools schema]
    S --> L[LLM decides to call a tool]
    L --> X[execute backend function]
    X --> L
```

Back to [Contents](#contents)

---

<a name="graph"></a>
## 11. Graph Query (Neo4j and Offline Bundle)

```mermaid
sequenceDiagram
    U->>CFG: agent_config.js fill Neo4j URI/user/password
    CFG->>N: POST /api/neo4j/connect → Neo4jClient.connect
    U->>So: ask "what is the relationship between these two entities in the graph"
    So->>Ag: agent calls graph_query (first action=schema, then action=cypher)
    Ag->>N: execute Cypher
    N-->>Ag: graph result JSON
    Ag-->>U: answer generated from the graph
```

- Connection details are stored in `state.neo4j`; the frontend connects directly or via the backend `/api/neo4j/connect`.
- The agent accesses the graph through `graph_query` (action=schema / cypher / search).
- An offline alternative, `graph_local` (`backend/tools/local_graph.py`), queries a bundled SQLite copy of the same curated graph with no network/Neo4j. It is decompressed on first use into `workspace/graph/truthcross.sqlite`, opened read-only, and exposed as action=schema / search / node / neighbors / sql. It remains available when Neo4j is unreachable.

Back to [Contents](#contents)

---

<a name="config"></a>
## 12. Agent Configuration and Skills

**Config panel** (`agent_config.js:initAgentConfigPanel()`) manages:
- Engine selection (custom = hand-written streaming / langchain)
- Permission mode (safe / ask / full)
- Tool toggles (`enabledTools`)
- Skill selection (`loadedSkills`, e.g. self-modify)
- MinerU token (`/api/config/mineru`)
- Neo4j connection

**Skills**: `skill_system.js` + `skill_tools.py`. Selected skill names are sent as `loaded_skills`; `_build_system_prompt()` (`agent.py`) reads skill descriptions and injects them into the system prompt. The skill bodies live in `skills/` + `skills/index.json`.

```mermaid
flowchart LR
    P[agent_config.js panel] --> S[(localStorage agentConfig)]
    S --> G[graph_rag requestBody]
    G --> A[agent.py _build_system_prompt]
    P -- MinerU token --> MM[/api/config/mineru/]
    P -- Neo4j --> NI[/api/neo4j/connect/]
```

Back to [Contents](#contents)

---

## Appendix: Frontend Load Order (index.html)

Script order is dependency order (earlier scripts provide global consts/functions to later ones):
```
state → dom → settings → image_tools → api(continuation/stop) → database → sidebar
→ branching → provider → messages(render/send) → editing → formatting
→ tools → graph_rag(Agent main engine) → agent_tools → skill_system
→ agent_config → ui → bubbles(upload) → bubble_actions(OCR) → utils → main
```
> Note: `graph_rag.js` (Agent main engine) loads before `ui.js`, but at runtime `updateSendButtonState`/`renderMessages` are called only after both scripts have loaded, so this is safe.

---

*This document is generated from the current workspace code (including: full backend file parsing, image multimodal, Hermes-style attachment file_id, tool consolidation, in-place continuation via mergeInto, stop button).*
