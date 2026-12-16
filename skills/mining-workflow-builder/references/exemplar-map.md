# Exemplar reading checklist

Read in this order. For each file, note (a) the invariant, (b) the part that is Fenton-specific and
must be replaced for the user's domain.

## 1. Orchestration

| File | What to extract |
|---|---|
| `skills/fenton-multiagent-mining/SKILL.md` | 11 stages, stage→executor table, division of labor, numbers/units/variable-level/contradiction/graph iron rules, "paths come from the user" |
| `skills/index.json` | How a skill entry is described (name, trigger-first description, version) |

## 2. Stage rules (references/)

| File | Invariant |
|---|---|
| `步骤一_文献筛选.md` | Inclusion/exclusion with evidence, three-way dedup (graph id / graph semantic / shared library), `pass/skip/manual` verdict |
| `步骤二_解析与归档.md` | Deterministic parse → full text + numbered figures/tables, archive map |
| `步骤三_工单生成.md` | One workorder per paper, explicit field list and output contract |
| `步骤四_图像挖掘.md` | Figure taxonomy, axis metadata (`label/unit/range_min/range_max`), `image_read` tagging |
| `步骤五_图文互证.md` | Findings ledger Q1–Q4, candidate contradictions only, no severity here |
| `步骤5B_图文互证补充裁决.md` | Batch-level arbiter, the only role that assigns severity, three-layer anchors |
| `步骤六_节点搭建与实体对齐.md` | Entity alignment rules, stable node ids, no orphans |
| `步骤七_schema填充与对账.md` | Field-level 【数】/【文】/【数|文】 typing, `{value,unit,raw}` triple, parallel per-experiment fillers |
| `步骤八_数值标准化与单位统一.md` | Independent LLM re-check, conversion table, revision loop back to filler |
| `步骤九_成品查验.md` | Auditor final gate, sampling and acceptance criteria |
| `步骤十_图谱导出与入库.md` | Export schema, Neo4j import, legacy cleanup, table export |
| `矛盾分类规范.md` | Two orthogonal axes: severity A–E and findings Q1–Q4; carrier is metadata |
| `图像类型与读取口径.md` | Which figure types are readable, pixel reading rules, what to refuse |

## 3. Subagent profiles

Call `list_subagent_templates()` for the current list. For each `fenton-*` role read:

- `system.md` — rules inlined (no skill dependency), evidence requirement, output JSON schema,
  `【STATUS】/【MISSING】/【CONFIDENCE】` line, what the role must NOT do.
- `agent.json` — title/description, `skills: []`, tool allowlist, params
  (`max_rounds`, `timeout`, `nudge/warn/abort`, `read_file_max_chars`,
  `tool_result_max_chars`, `user_context_max_chars`, `max_images`).

Map roles to the new domain:

| Exemplar role | Generic function | Keep? |
|---|---|---|
| `fenton-screener` | scope gate + dedup | always |
| `fenton-workorder` | per-paper task package | always (or main-control script at small scale) |
| `fenton-image` | figure/table/scheme mining | if visual data matters |
| `fenton-verifier` | figure↔text↔table cross-check | always |
| `fenton-arbiter` | batch-level contradiction severity | if contradictions expected |
| `fenton-node` | entity alignment | if building a graph |
| `fenton-schema-catalyst` / `-experiment` | schema filling | always, rename entity types |
| `fenton-normalizer` | independent units/numbers review | always if quantitative data |
| `fenton-auditor` | final gate | always |

## 4. Scripts (deterministic layer)

Read the header docstring and `main()` argument list of:

```
step0_preprocess.py        step0b_mineru_reparse.py    step0c_clip_figures.py
step2_split.py             step2b_task_packages.py     step2c_verify_packages.py
step3_merge_results.py     step4_assemble_verified.py  step4c_errata.py
step5b_arbitrate_merge.py  step5b1_pollutant_align.py  step7_reconcile.py
step9_numeric_normalize.py step10_graph_export.py      step10b_clean_legacy.py
step12_table_export.py     validate_sop_export.py      build_report.py
```

Extract: file naming convention (`00_screening.json`, `04_figure_ledger.json`,
`06_schema.json`, `07_contradiction_ledger.json`, ...), idempotency, `--dry-run` pattern, and which
checks are pure rule checks (safe for scripts).
