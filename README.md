# C4EAI · TruthCross — An In-House Research Assistant Agent

A multi-user, multi-tool agent for research assistance and a shared knowledge base. The frontend is a pure static SPA and the backend is FastAPI. Built in are a shared Wiki, Neo4j knowledge-graph retrieval, MinerU batch PDF parsing, web search, file processing, code execution and a skill system.

> The design follows [Hermes Agent](https://github.com/NousResearch/hermes-agent): tool capabilities are supplied by OpenAI function-calling schemas, skills are listed briefly in the system prompt as `<available_skills>`, and their details are loaded on demand with `skill_view`.

---

## 🧬 TruthCross · End-to-End Literature Mining Workflow

This repository also ships **TruthCross**, an end-to-end multimodal data-mining and knowledge-graph workflow for catalysis literature ([`skills/fenton-multiagent-mining/`](skills/fenton-multiagent-mining/SKILL.md), v3.4.8). It chains literature screening, parsing and archiving, figure mining, figure-text cross-verification, node alignment, schema filling and graph ingestion into one reproducible pipeline, with support for cross-paper reasoning and continuous ingestion.

See **[TRUTHCross.md](TRUTHCross.md)** for the full description and usage statement. For help using the agent itself, see the **[User Guide](USER_GUIDE.html)**.

### Building a workflow for a new chemistry domain

The Fenton pipeline is also a **reference design**. The [`mining-workflow-builder`](skills/mining-workflow-builder/SKILL.md) skill teaches the agent to read that skill, its subagent profiles and its scripts, then generate a task-specific high-precision, multi-source cross-verification workflow for a different domain (adsorption, photocatalysis, batteries, etc.). Generation uses `list_subagent_templates` + `subagent_profile_write` (new subagent profiles under `backend/agents/`, available immediately) together with `skill_write`. Just ask the agent to "build a mining workflow for <your domain>" and supply a sample literature directory for validation.

---

## ⚡ Quick Start (Windows)

### Option 1: Clone and launch with one click (recommended)

```bash
git clone https://github.com/C4E-JNU/C4E.git
cd C4E
bootstrap.bat
```

The first run of `bootstrap.bat` does three things automatically:

1. Downloads the ~200 MB portable runtime package from [Releases](https://github.com/C4E-JNU/C4E/releases) (bundling Python 3.11, all dependencies and embedding models);
2. Extracts **only the runtime** (`python\`, `model_cache\`, `C4EAI.exe`) into the current directory. Your cloned source files are never overwritten, so you always run the code from this repository;
3. Starts the backend and opens <http://127.0.0.1:8080> in your browser.

From the second run onward, just double-click `start.bat`; it will not download again. If no Release has been uploaded, the script falls back to creating a `.venv` with the system Python and installing dependencies.

### Option 2: Download the portable package directly

If you do not want to use Git, download `C4EAI-Portable.zip` from [Releases](https://github.com/C4E-JNU/C4E/releases), extract it and double-click `start.bat`. The portable package does not require an installed Python.

### Option 3: Run from source (developers)

```bash
git clone https://github.com/C4E-JNU/C4E.git
cd C4E/backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cd ..
python start.py
```

Then visit <http://127.0.0.1:8080>. It listens on localhost only by default; to allow phones/tablets on the same LAN, set `C4EAI_HOST=0.0.0.0` before starting.

---

## 🔧 First-Time Configuration

Open the **Config** panel in the top-right corner:

1. **LLM (required)**: DeepSeek, Qwen, OpenAI, or any OpenAI-compatible endpoint — supply the Base URL, API key and model name.
2. **Neo4j (optional)**: supply your own instance if you use the graph features. We recommend **hardcoding** the connection in
   `backend/tools/neo4j_local.py` (excluded by `.gitignore`, so it never enters the repository or the portable package):

   ```python
   NEO4J_URI = "neo4j+s://<instance>.databases.neo4j.io"
   NEO4J_USERNAME = "<user>"
   NEO4J_PASSWORD = "<password>"
   NEO4J_DATABASE = "<database>"
   ```

   Without that file the backend falls back to `skills/fenton-multiagent-mining/scripts/neo4j.env`; if neither exists you can still fill in the connection in the settings panel. The backend does not read `NEO4J_*` environment variables. Once connected the status indicator turns green, and the password is never sent back to the frontend.

   **Bundled credentials for the portable package (optional)**: `python scripts/make_neo4j_secret.py` writes obfuscated connection details to
   `dist_private/neo4j_secret.py`; `build_portable.py` packs it into the zip as `backend/tools/neo4j_secret.py`.
   After extraction no plaintext URI/password is searchable; note this is **reversible obfuscation**, not hashing (a hash cannot be reversed, so the software could not use it to connect). A determined attacker can still recover it. For real isolation, use a server-side proxy.
3. **MinerU token (optional)**: needed for batch PDF parsing; you must supply your own account.
4. **Tools / skills**: enable as needed. With `fenton-multiagent-mining` enabled you can launch the TruthCross pipeline against a chosen literature directory.

> If some tools are still off after an upgrade, click **Select all** next to the "Tools" heading, or run
> `localStorage.removeItem('ragagent-agent-config')` in the browser console and refresh. New versions migrate old saved settings to
> `settingsRev=3`, enabling `graph_query`, `delegate_task` and the file/terminal tools in one pass.

### Graph vector dimension

The application uses `BAAI/bge-small-zh-v1.5` by default (**512 dimensions**). If an imported older graph has 384-dimensional vector indexes, vector search in `graph_query` will report a dimension mismatch. Run a read-only check first:

```bash
python scripts/check_vector_compat.py --env skills/fenton-multiagent-mining/scripts/neo4j.env
```

If rebuilding is needed, run the following (it deletes and recreates five vector indexes, then re-embeds nodes; runtime depends on the node count):

```bash
python scripts/rebuild_graph_embeddings.py --env skills/fenton-multiagent-mining/scripts/neo4j.env --apply
```

---

## 📚 Documentation

| Document | When to read it |
|---|---|
| [TRUTHCross.md](TRUTHCross.md) | TruthCross capabilities, deployment, walkthrough and usage statement |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Before changing code — frontend/backend file responsibilities, complete API table, core flows |
| [CHANGELOG.md](CHANGELOG.md) | To understand "why is it written this way" — dated change log with reasons and affected files |

---

## ✨ Features

| Module | Description |
|---|---|
| 🧠 **Agent engine** | Both a hand-written streaming engine (custom) and LangChain |
| 🌐 **Knowledge graph** | `graph_query` (Neo4j: schema / cypher / search) and `graph_local` (bundled offline SQLite graph: schema / search / node / neighbors / sql; no network or Neo4j required) |
| 📄 **Literature parsing** | MinerU v4 batch PDF → Markdown |
| 🔍 **Web search** | `web_search` / `web_extract`, free Bing scraping without an API key |
| 📎 **File parsing** | pdf / docx / xlsx / xls / pptx / odt / txt |
| 🖼️ **Image multimodal** | Backend converts images to base64 for the vision model |
| 💻 **Code execution** | `run_code` (sandbox) + `terminal` (real project environment) |
| 🗂️ **File tools** | `read_file` / `write_file` / `list_files` |
| 💾 **Skill system** | SKILL.md + `skill_view` / `skill_write`; subagent generation via `subagent_profile_write` |
| 🎛️ **Permission modes** | safe / ask / full access |
| 🔤 **Tool / skill selection** | Grouped checkboxes in the config panel |

---

## 🏗️ Architecture

```
Frontend (static SPA)                   Backend (FastAPI, :8080)
┌─────────────────────┐     ┌──────────────────────────────────┐
│ index.html / js/*   │     │ app.py  (all /api/* endpoints)   │
│  messages.js render │     │  agent/agent.py                  │
│  graph_rag.js Agent │ ←→  │    stream_agent (custom)         │
│  agent_config.js    │ SSE │    stream_agent_lc (LangChain)   │
│  tool/skill toggles │     │  agent/tools.py tools_registry   │
└─────────────────────┘     │  tools/  (backend tools)         │
                            └──────────────────────────────────┘
```

See [ARCHITECTURE.md](ARCHITECTURE.md) for details.

---

## 📦 Maintainers: Building the Portable Package

`scripts/build_portable.py` builds the package from this repository's source plus a Python runtime with dependencies already installed:

```bash
python scripts/build_portable.py --runtime D:\C4EAI-build\payload --out dist\C4EAI-Portable.zip
```

Then upload `dist\C4EAI-Portable.zip` to GitHub Releases, keeping the asset name `C4EAI-Portable.zip`. `start.bat` fetches it via `releases/latest/download/C4EAI-Portable.zip`.

---

## 🔐 Security Notes

- The repository contains no real API keys, Neo4j passwords or internal addresses; configure those locally.
- `.env`, `neo4j.env`, `workspace/`, `model_cache/` and `python/` are all excluded by `.gitignore`.
- The agent can read/write files and run terminal commands. Run it in an isolated directory or container, and back up important data first.

---

## 📄 LICENSE

This project is released under the [MIT License](LICENSE).

## 🙏 Acknowledgements

- Architecture and design inspired by [Hermes Agent](https://github.com/NousResearch/hermes-agent)
- MinerU: PDF parsing
- LangChain: agent framework (optional engine)
