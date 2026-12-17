# Bundled offline graph

`truthcross.sqlite.gz` is a compressed SQLite copy of the curated TruthCross
catalysis-degradation knowledge graph (46,289 nodes / 100,874 edges across
30 node labels and 30 relationship types). It ships with the application so the
graph is queryable offline, with no Neo4j server, credentials or network.

## How it is used

- `backend/tools/local_graph.py` decompresses this file into
  `workspace/graph/truthcross.sqlite` on the first `graph_local` query.
- The database is opened read-only (`mode=ro`) and the SQL tool allows only a
  single `SELECT` / `WITH` statement.
- `graph_local` is registered in `backend/agent/tools.py` alongside (not
  replacing) the Neo4j-backed `graph_query` tool.
- The database carries a self-contained FTS5 (trigram) index over selected
  node properties, so `action=search` also matches authors, journals, DOIs,
  quoted evidence and experimental conditions — not only node names/keys.
  Substring and CJK queries work and take milliseconds. All 1,812 contradiction
  nodes also carry `ledger_xlsx` / `ledger_row` for row-exact traceability into
  the deposited supporting-data spreadsheet.
- An older extracted `workspace/graph/truthcross.sqlite` that predates the FTS
  index is detected and transparently replaced from this bundle on first use.

## Rebuilding the bundle

The source is the audited `graph_export` directory from the TruthCross supporting
data (fixed duplicate edges, empty targets and one dangling catalyst key; see the
submission's `manifest.json` quality notes).

```bash
# inspect the source without writing anything
python scripts/import_graph.py --check

# rebuild the database from the source export
python scripts/import_graph.py --src <graph_export dir>

# restore/decompress the shipped bundle instead
python scripts/import_graph.py --from-bundle

# refresh this file after rebuilding the database
gzip -c workspace/graph/truthcross.sqlite > backend/bundled/truthcross.sqlite.gz
```

The runtime database under `workspace/` is gitignored; only the compressed file
in this directory is versioned and included in the portable package.
