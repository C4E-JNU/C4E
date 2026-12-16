# Archived Scripts (archived 2026-10-06 during the full-pipeline review)

These scripts have **zero references anywhere in the repository** (they are not imported or invoked by any reference document, profile or other script) and have been moved out of `scripts/`. They are kept only as historical reference. **Do not call them in the current workflow.**

| Script | Description |
|---|---|
| `fix_schema_nesting.py` | Early "schema nesting fix" patch (moved a top-level `experiments` block back under `catalysts`); the current structure is emitted directly by the `fenton-schema` profile and checked by `step7_reconcile.py` |
| `gen_package_prompts.py` | Hand-written package prompt generator; today `step2b_task_packages.py` emits `task.json` and package prompts are defined in `fenton-image/system.md` |
| `pdf_extract_figures.py` | Early loose figure extractor; `step0c_clip_figures.py` now crops figures by bbox from `content_list` |
| `setup_batch.py` | Old batch scaffolding |
| `step12_graph_enrich.py` | Graph-enrichment patch; `step10_graph_export.py` now computes `material_family` / `loading_pct` directly, so this has been reduced to a historical-batch patch tool |
| `make_paper_report.py` | Even earlier single-paper report generator, superseded by `build_report.py` (it contains the old `e3_flag` / `E1/E2` criteria — do not reuse) |
