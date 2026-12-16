# Generation templates

Fill every `{{...}}` placeholder. Keep the structure; replace the domain content.

## A. Coordinating skill (`skills/<task>-mining/SKILL.md`)

````markdown
---
name: {{task}}-mining
description: Mine {{domain}} literature for {{target data}} with multimodal cross-verification. Use when the user supplies papers on {{domain}} and wants...
version: 1.0.0
---

# {{Domain}} Multimodal Mining Pipeline

## When to use
...

## Stage table
| # | Stage | Executor | Output | Acceptance |
|---|-------|----------|--------|------------|
| 1 | Screening | <role>-screener | 00_screening.json | pass/skip/manual with evidence |
| 2 | Parse & archive | main-control script | 01_archive/ | full text + figure/table maps |
| ... |

## Division of labor
Semantic judgment → subagents ({{role list}}); deterministic IO → scripts (step0_, step2_, ...).

## Iron rules
- Evidence: every value carries {{quote/cell/panel/page}}.
- Numbers: `{value, unit, raw}`; unit preserved; independent review by {{normalizer role}}.
- Contradictions: findings {{Q1..Q4}} inside paper; severity {{A..E}} at batch level; carrier is metadata.
- Graph: {{node labels}} / {{edge types}}; three-layer anchors if disputes are stored.
- Paths: supplied by the user.

## Start
Read `references/{{stage1}}.md` and execute stage 1.
````

## B. Stage reference (`references/<stage>.md`)

````markdown
# Stage {{n}} — {{name}}

## Dispatch template

    delegate_task(tasks=[{
      "profile": "{{role-name}}",
      "prompt": "Paper: {{path}}\nTask: ...\nReturn JSON: ..."
    }])

## Acceptance checklist
- [ ] every claim has a quote / figure panel / page
- [ ] missing fields marked {{NR|null}}; no guessing
- [ ] status line present

## Output schema (JSON)

    {"paper_id": "...", "items": [{"field": "...", "value": ..., "unit": "...", "raw": "...", "evidence": "..."}]}
````

## C. Subagent `system.md`

````markdown
# {{Role title}}

You are the {{role}} in the {{task}} mining pipeline. You only do {{specific job}}.
All rules are inlined here; you have no skills to load.

## Tools and reading
| Situation | Tool |
|---|---|
| archived markdown | read_file (offset for continuation) |
| PDF only | read_pdf / mineru_parse |
| dedup | graph_query / shared_search |

## Decision rules
| Verdict | Criterion |
|---|---|
| ... | ... with exact original-text evidence |

## What you must NOT do
- no guessing, no filling from world knowledge
- no severity judgement if you are not the arbiter
- no graph writes

## Output contract
Return JSON with the fields below, then one final line:

    【STATUS】done|partial|blocked
    【MISSING】comma-separated missing fields or "none"
    【CONFIDENCE】high|medium|low
````

## D. `agent.json` skeleton

```json
{
  "title": "Short role title",
  "description": "When to dispatch this role and what it returns; one paragraph.",
  "skills": [],
  "tools": ["read_file", "list_files", "search_files"],
  "model": {"model": "", "base_url": ""},
  "params": {
    "max_rounds": 8,
    "timeout": 900,
    "nudge": 240, "warn": 540, "abort": 900,
    "read_file_max_chars": 100000,
    "tool_result_max_chars": 120000,
    "tool_result_preview_chars": 3000,
    "user_context_max_chars": 8000,
    "max_images": 0
  }
}
```

Set `max_images: 3` and add vision-capable tools only for image-mining roles; keep verifiers
and normalizers read-only. Use `skills: []` unless the role genuinely needs a separate skill —
exemplar profiles inline all rules in `system.md`.
