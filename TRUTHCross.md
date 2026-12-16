# TruthCross · An End-to-End Multimodal Data-Mining Workflow for Catalysis Literature

**TruthCross** is an end-to-end multimodal data-mining workflow for scientific literature, and **all of its source code is in this repository**: the workflow skill package [`skills/fenton-multiagent-mining/`](skills/fenton-multiagent-mining/SKILL.md) (v3.4.8), the sub-agent profiles in `backend/agents/`, the pipeline scripts in `skills/fenton-multiagent-mining/scripts/`, plus the bundled agent backend (`backend/`) and frontend (`index.html` + `js/`). A researcher can clone TruthCross to a local machine, configure an LLM, and use cross-paper reasoning and data-mining features. The first target corpus is heterogeneous Fenton catalysis-degradation literature; the workflow itself is system-agnostic and can be migrated to other catalytic systems by replacing the schema, field lists and decision criteria.

---

## What It Does

| Capability | Description |
|---|---|
| **Dual-channel data mining** | Text (body, tables) and figures (curves, bar charts, micrographs, etc.) are extracted in parallel; each field is emitted as a `{value, unit, raw}` triple so units and original text are never lost |
| **Cross-modal cross-verification** | Figures, tables and text are checked against each other within a paper; inconsistencies enter a suspicious-data ledger with source anchors (figure/table number, page, original excerpt) |
| **Knowledge graph** | After node alignment, data are exported and ingested into Neo4j: paper / catalyst / experiment / variable level / curve / stability record / suspicious entry, with typed and valued edges |
| **Cross-paper reasoning** | Ask in natural language; the system translates the question into path queries and grouped statistics over the graph and returns results together with the original anchors |
| **Continuous extension** | New papers can be ingested continuously; the pipeline is reproducible and verifiable step by step (10 steps plus a batch-level 5B adjudication) |

---

## Deployment (Local)

```bash
git clone https://github.com/C4E-JNU/C4E.git
cd C4E
start.bat        # Windows: start the backend (:8080) and open the frontend
```

After startup visit <http://127.0.0.1:8080>. On first use, complete three steps in the agent configuration panel:

1. **Configure an LLM**: DeepSeek / Qwen / any OpenAI-compatible endpoint, with an API key;
2. **Connect Neo4j (optional)**: copy `skills/fenton-multiagent-mining/scripts/neo4j.env.example` to `neo4j.env` and fill in your own Neo4j instance; features that do not depend on the graph work without it;
3. **Configure a MinerU token** (PDF parsing; bring your own, no shared instance is provided).

Then enable `fenton-multiagent-mining` in the tool/skill toggles to launch mining against a chosen literature directory.

> Dependencies: Python 3.10+ (3.11/3.12 recommended); Neo4j (Aura or local); a MinerU API token. See [README.md](README.md) for details.

An **offline bundled graph** is also included: `graph_local` queries a compressed SQLite copy of the curated graph (46,289 nodes / 100,874 edges) with no network, Neo4j instance or credentials required. Use `action=schema | search | node | neighbors | sql`; the database is read-only.

### Generalizing the workflow

The Fenton pipeline doubles as a design exemplar. The `mining-workflow-builder` skill reads its orchestration, subagent profiles and scripts, then generates a domain-specific, multi-source cross-verification workflow for other chemistry topics. It writes new skills with `skill_write` and new subagent profiles with `subagent_profile_write`; generated profiles are picked up by `delegate_task` without a backend restart.

---

## Walkthrough

**Data mining** — place a batch of PDFs in one directory and tell the agent "mine the papers in this directory". The orchestrator advances in order: literature screening → parsing and archiving → work-order generation → figure mining → figure-text cross-verification → adjudication of discrepancies → node alignment → schema filling → unit review → final quality check → graph ingestion.

**Cross-paper reasoning** — for example, "How do removal-efficiency distributions differ between Fe-based and Cu-based catalysts across pH ranges?" The system converts this into graph queries, returns a grouped statistics table, and attaches the source experiment, DOI and figure number to every value.

---

## Usage Statement

- **For academic exchange only.** It must not be used commercially, nor for bulk scraping of other people's data.
- **A fixed work area is used by default.** TruthCross only reads and writes its project-local working directories and caches; it does not proactively traverse the whole disk.
- **File-access permission risk.** The agent can read/write files and execute terminal commands. **Be careful when granting TruthCross access to directories containing important files**; any resulting damage to your important files is your own responsibility. Run it in an isolated directory, under a separate account, or in a container, and back up important data beforehand.
- The preconfigured shared laboratory Neo4j instance is for trial and collaboration only; do not write sensitive or personal data to it.

## Citation

- **Code repository**: <https://github.com/C4E-JNU/C4E>
- **Paper**: TruthCross: Cross-Verification-Enhanced Multi-Agent Data Mining with Simultaneous Suspicious Data Discovery from Catalysis Literature—A Case Study on Heterogeneous Fenton Reactions (under submission; DOI to be added).

If this workflow helps your research, please cite both the paper and the code repository.
