# Archived: Local Entity Mini-Databases (reviewed 2026-10-06)

`catalyst_db.json` / `pollutant_db.json` / `processed_dois.json` have **zero references** inside the skill package: entity alignment and de-duplication now go through the Neo4j collaborative knowledge graph (`step5b1_pollutant_align.py` + PubChem / CACTUS). The local JSON mini-databases no longer take part in the workflow. They are kept only as historical samples — **do not write to them again**.
