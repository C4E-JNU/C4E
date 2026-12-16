---
name: mining-workflow-builder
description: Build a task-specific, high-precision multi-source cross-verified workflow for general chemical literature mining. Use when the user asks for multimodal literature mining, data extraction, contradiction auditing or knowledge-graph construction on a chemistry domain other than (or beyond) heterogeneous Fenton, or asks to turn the Fenton demonstration into a reusable workflow for their own topic.
version: 1.0.0
---

# Multimodal Chemical Literature Mining — Workflow Builder

You are the **workflow architect**. The `fenton-multiagent-mining` skill and its subagents are the
reference implementation: one of the most complex demonstration workflows for multimodal chemical
literature mining in this repository. Your job is not to repeat it verbatim, but to **read its design,
extract the invariants, and assemble a task-specific workflow** with the same level of rigor.

## When to use

- A user asks to mine papers on adsorption, photocatalysis, batteries, electrocatalysis, polymers,
  sensors, or any other chemistry/materials topic with figures, tables and text.
- A user asks to "do something like the Fenton workflow" for their own literature set.
- A user asks to add a skill + subagents for a literature-mining task.

Do **not** use for: running the existing Fenton pipeline itself (use `fenton-multiagent-mining`),
or for single-paper contradiction checks (use `literature-contradiction`).

## Hard principles (invariants — never trade these away)

1. **Semantic judgment goes to subagents; deterministic IO goes to the main-control scripts.**
   A different model instance is required to catch the first instance's bias. Parsing, matching,
   merging, numeric normalization and graph export stay in scripts so they are reproducible.
2. **Multi-source cross-verification is mandatory.** Every quantitative claim must be traced to at
   least two of: main text, table, figure caption, figure pixels, knowledge graph, web/original DOI.
   Record which sources agreed and which disagreed — never silently pick one.
3. **Evidence first, value second.** Each extracted value carries an exact quote / figure panel /
   table cell / page number. No value without provenance. Missing = `NR` / `null`, never guessed.
4. **Separate "reading error" from "real disagreement".** Keep two orthogonal axes: internal
   consistency findings (e.g. Q1–Q4: self-contradiction, figure/text mismatch, OCR artifact,
   consistent) and contradiction severity (A–E). Carrier (text/table/figure) is metadata, not a class.
5. **Numbers are triples.** `{value, unit, raw}` — unit and original string are preserved
   permanently; graph import flattens to `<field>`, `<field>_unit`, `<field>_raw`. Never compare
   1.9 nm with 19 Å without normalization.
6. **Independent re-check for numbers and units.** The extractor produces the triple; a separate
   normalizer/verifier reviews legality and conversions and can send it back for revision.
7. **Graph anchors are three-layer and zero-orphan.** Dispute → Paper (mandatory),
   → Experiment, → Figure; each with a one-line `trace`. Archived non-real contradictions keep
   their nodes with an archive label (never hard-delete).
8. **Every role ends with a machine-readable line**: `【STATUS】done|partial|blocked`,
   `【MISSING】...`, `【CONFIDENCE】high|medium|low`.
9. **Paths are supplied by the user.** Never hardcode a paper directory or a paper count.

## Step 1 — Read the reference implementation (mandatory, do not skip)

Call `list_subagent_templates()` to discover the exemplars, then read these with `read_file` /
`skill_view` before designing anything:

- `skills/fenton-multiagent-mining/SKILL.md` — the 11-stage pipeline, division of labor, and the
  iron rules on numbers, units, variable levels and contradiction taxonomy.
- `skills/fenton-multiagent-mining/references/` — read at minimum:
  `步骤一_文献筛选.md`, `步骤二_解析与归档.md`, `步骤三_工单生成.md`, `步骤四_图像挖掘.md`,
  `步骤五_图文互证.md`, `步骤5B_图文互证补充裁决.md`, `步骤六_节点搭建与实体对齐.md`,
  `步骤七_schema填充与对账.md`, `步骤八_数值标准化与单位统一.md`, `步骤九_成品查验.md`,
  `步骤十_图谱导出与入库.md`, `矛盾分类规范.md`, `图像类型与读取口径.md`.
- `backend/agents/fenton-*/system.md` and `agent.json` — role boundaries, evidence requirements,
  tool allowlists, model and context parameters (long-context screener, vision-enabled image miner,
  read-only normalizer, etc.).
- Scripts in `skills/fenton-multiagent-mining/scripts/` — especially `step0_preprocess.py`,
  `step2_split.py`, `step2b_task_packages.py`, `step2c_verify_packages.py`, `step3_merge_results.py`,
  `step4_assemble_verified.py`, `step5b_arbitrate_merge.py`, `step7_reconcile.py`,
  `step9_numeric_normalize.py`, `step10_graph_export.py`, `validate_sop_export.py`.
  These show which checks are deterministic and what file naming convention each stage expects.

Use `references/exemplar-map.md` as the guided reading checklist.

## Step 2 — Fit the workflow to the requested task

Ask the user (or infer and state explicitly) these six things before generating:

| Item | Question |
|---|---|
| Scope | Which systems/substrates are in or out? Give inclusion and exclusion rules. |
| Sources | PDFs? Scans? Web/DOI? Existing graph? Which modalities are available? |
| Schema | Which entities, fields and units matter? Provide a field list with 【数】/【文】 types. |
| Verification | Which sources can cross-check each other? What counts as a real contradiction? |
| Output | Tables, CSV, figures, graph import, audit ledger — which are required? |
| Scale | Paper count, batch size, parallelism, model budget. |

Then decide which of the 11 stages to keep, merge, rename or drop. Always keep: screening,
parsing/archiving, workorder, multimodal mining, cross-verification, independent numeric review,
final audit, export. Drop graph ingestion only if the user wants no graph.

## Step 3 — Generate the workflow artifacts

Use `skill_write` for the coordinating skill and its references, and
`subagent_profile_write` for each role. Follow `references/templates.md` for the exact skeletons.

1. `skill_write` → `skills/<task>-mining/SKILL.md` with YAML frontmatter
   (`name`, `description` with a trigger phrase in the first 57 chars, `version`).
   Include a stage table (stage / executor / reference file), the division of labor, and links to
   the task's own reference files and scripts.
2. `skill_write` → `references/*.md`: one file per stage, each containing the dispatch template,
   acceptance checklist, and output JSON schema. `references/contradiction-policy.md` defines the
   domain-specific severity and finding classes.
3. `subagent_profile_write` → for each role, write `system.md` (full inlined rules, evidence
   requirements, output schema, status line) and `agent.json` (title, description, `skills: []`,
   tool allowlist, params). Check `list_subagent_templates()` first and mirror the exemplar's
   parameter shape for the analogous role.
4. `skill_write(file_path="scripts/...")` → deterministic scripts only; copy the reference
   naming (`step0_`, `step2_`, `step3_`, ...), keep IO explicit, and add a `--dry-run` mode.
5. Register the new skill by writing its `SKILL.md` — `skill_write` updates `skills/index.json`
   automatically. Subagents need no registration: `load_profiles()` rescans the directory.

## Step 4 — Validate before handing over

- Call `skill_view` on the new skill and each reference; `list_subagent_templates()` and
  `read_file` to confirm the new profiles parse. A malformed `agent.json` is shown as a warning
  profile — fix it before proceeding.
- Run any script you wrote with `--dry-run` on a tiny sample supplied by the user.
- If contradiction logic is involved, write a regression fixture like
  `scripts/test_contradiction_v1.py` and require all cases to pass.
- Report to the user: generated skill name, role list, stage list, files written, and the exact
  command/prompt to start the first run. State clearly what was **not** validated.

## Pitfalls (learned from the exemplar)

- Do not copy the Fenton inclusion criteria into a new domain — only copy the *structure*.
- Do not duplicate role rules in both SKILL.md and system.md; the profile's `system.md` is the
  single source of truth for "how to judge", otherwise the two copies drift.
- Do not put unit conversion in a deterministic script for semantic strings; use a second LLM
  pass (the exemplar's step 8 exists for this reason).
- Do not emit a whole dataset in one subagent task; use the workorder/task-package pattern.
- Do not let figure-only estimates masquerade as text values; tag them `image_read` with uncertainty.
- Do not enable `subagent_profile_write` inside subagents (read-only allowlist) — only the main
  agent generates workflows.
