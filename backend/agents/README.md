# Sub-Agent Profiles

Decision by the user on 2026-10-04: "a subagent / xxagent should carry its corresponding skill directory, tool directory, and runtime/model parameters. **Do not share them with the main agent.**"

## Directory Convention

```
backend/agents/
├── reader/                   # one profile = one directory
│   ├── agent.json            # profile body: skill allowlist, tool allowlist, params, model
│   ├── system.md             # dedicated system prompt (the **only** place for the prompt — do not also write it in agent.json)
│   ├── skills/               # optional: private skill directory (with index.json).
│   │                         #   if present → the sub-agent sees only this; the main agent's skills/ are invisible to it
│   └── tools/*.py            # optional: private tools (capabilities the main agent lacks)
└── verifier/
    ├── agent.json
    └── skills/               # example of a private skill directory
        ├── index.json
        └── data-audit/SKILL.md
```

A profile with no directory and no `agent.json` does not exist — built-in profiles (contradiction / extraction / verify) remain available for backwards compatibility with the old `tasks[].role` notation.

## agent.json Fields

| Field | Description | Default |
|---|---|---|
| `title` / `description` | Human-readable name and description (used by the frontend/orchestrator to pick a profile) | empty |
| ~~`system_prompt`~~ | **Deprecated**: kept only as a fallback for built-in profiles `contradiction`/`extraction`/`verify`. Directory-based profiles must put their prompt in `system.md`; if both are present, `system.md` wins and the JSON copy is a **dead field that is never read** | empty |
| `skills` | Skill allowlist. `null` = unrestricted; `[]` = all disabled; `["a"]` = only `a` | `null` |
| `skills_dir` | Name of the skill directory relative to the profile directory; if present it **replaces** the global `skills/` | `skills` |
| `tools` | Global tool allowlist (read-only tools). `null` = default full read-only set; `[]` = no tools | `null` |
| `tools_dir` | Private tool directory name (relative to the profile directory) | `tools` |
| `allow_write` | Whether to unlock write tools (off by default, see `write_tools`) | `false` |
| `status_line` | Append a `【STATUS】/【MISSING】/【CONFIDENCE】` status line at the end of the conclusion | `true` |
| `model.model` / `base_url` / `api_key` / `temperature` / `max_tokens` | Profile-specific model; fields left out are inherited from the orchestrator | all blank = inherit |
| `params.max_rounds` | Round limit; omitted = use the sub-agent round setting | `null` |
| `params.timeout` / `nudge` / `warn` / `abort` | Three-level timeouts (seconds); omitted = use settings | `null` |
| `params.read_file_max_chars` | **Max characters per read** (main agent default 20000) | `20000` |
| `params.tool_result_max_chars` | Cap on a single tool result injected into the sub-agent context | `4000` |
| `params.tool_result_preview_chars` | Preview length pushed to the frontend | `2000` |
| `params.user_context_max_chars` | Truncation length for context passed in by the orchestrator | `6000` |
| `params.max_images` | Max images inlined in one step | `3` |

## Two Sources of the Tool Allowlist

1. **Global read-only tools**: taken from `SUBAGENT_TOOL_ALLOWLIST` (one shared implementation, no duplicated code).
   Additional tools available via `SUBAGENT_EXTRA_READ_TOOLS` (find_files / search_files / list_outputs) — but they are granted only if **explicitly listed** in the profile's `tools`.
2. **Private tools**: `agents/<name>/tools/*.py`, where a module exposes `TOOLS = [tool, ...]`
   or `def register(registry): ...`. Private tools are not restricted by the global allowlist (they are capabilities the main agent does not have), but **should be read-only by default**; writing requires `allow_write: true` + `write_tools: [...]`.
   ⚠️ Private tools are **directory-scoped and not shared across profiles**: `fenton-screener/tools/read_pdf.py` and
   `fenton-verifier/tools/read_pdf.py` are **duplicate copies of the same source** — change one and you must sync the other.

## When Changes Take Effect

- Editing `agent.json` / `system.md` / private skills: **effective on the next dispatch** (files are re-read on each dispatch).
- Editing `tools/*.py`: cached by file mtime; reloaded on the next dispatch after a change.
- In-process isolation uses contextvars; concurrently dispatched sub-agents of different profiles do not contaminate each other.

## Built-in Profiles

| Name | Purpose |
|---|---|
| `contradiction` | Literature contradiction checking (original role preset) |
| `extraction` | Data extraction (original role preset) |
| `verify` | Data verification (original role preset) |

## Self-Check

```
cd backend && python -c "import json; from agent import profiles as p; print(json.dumps(p.describe_profiles(), ensure_ascii=False, indent=2))"
```

Or call the endpoint: `GET /api/agents/profiles`.
