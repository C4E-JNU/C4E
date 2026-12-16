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
