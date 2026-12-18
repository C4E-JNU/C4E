# -*- coding: utf-8 -*-
"""Offline bundled graph tests: bundle extraction, schema, search, node traversal, read-only SQL.

Run (project root):  python -m unittest backend.tests.test_local_graph -v
Or (backend dir):    python -m unittest tests.test_local_graph -v
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from tools import local_graph  # noqa: E402


class TestBundledGraph(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Redirect the runtime DB to a temp dir so tests never touch the user's workspace.
        cls._tmp = tempfile.mkdtemp(prefix="tc-graph-test-")
        cls._db = Path(cls._tmp) / "graph" / "truthcross.sqlite"
        cls._patch = mock.patch.object(local_graph, "db_path", return_value=cls._db)
        cls._patch.start()

    @classmethod
    def tearDownClass(cls):
        cls._patch.stop()
        import shutil
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_01_bundle_exists_and_extracts(self):
        self.assertTrue(local_graph.BUNDLED_DB_GZ.is_file(),
                        f"bundled graph missing: {local_graph.BUNDLED_DB_GZ}")
        self.assertTrue(local_graph.available())
        self.assertTrue(self._db.is_file())
        s = local_graph.stats()
        self.assertGreater(sum(s["labels"].values()), 40000)
        self.assertGreater(sum(s["rels"].values()), 90000)
        self.assertIn("Catalyst", s["labels"])
        self.assertIn("Paper", s["labels"])

    def test_02_schema_text(self):
        text = local_graph.schema_text()
        self.assertIn("TruthCross local graph", text)
        self.assertIn("Node labels", text)
        self.assertIn("Relationship types", text)
        self.assertIn("nodes(id, label, key, name, props)", text)

    def test_03_search_nodes(self):
        text = local_graph.search_nodes("Fe3O4", limit=5)
        self.assertNotIn("must not be empty", text)
        self.assertIn("matched", text)
        self.assertIn("[Catalyst]", text)
        # Paper title search should also work (name vs key).
        self.assertIn("matched", local_graph.search_nodes("Khovanets", limit=5))

    def test_03b_fts_property_search(self):
        # Author / journal / quote live only in props -> require FTS-backed search.
        self.assertIn("[Paper]", local_graph.search_nodes("Makido", limit=5))
        self.assertIn("[Paper]", local_graph.search_nodes("Applied Catalysis", limit=5))
        self.assertIn("[Contradiction]", local_graph.search_nodes("conclusion contradicted", limit=5))
        # CJK substring search.
        self.assertIn("matched", local_graph.search_nodes("四环素", limit=5))

    def test_03c_search_short_query_fallback(self):
        # <3 chars cannot use trigram tokenizer; must fall back to LIKE, not error.
        self.assertIn("matched", local_graph.search_nodes("pH", limit=3))
        self.assertNotIn("No nodes", local_graph.search_nodes("pH", limit=3))

    def test_03d_neighbors_invalid_direction_tolerated(self):
        # Stray model output must degrade to "both", not emit invalid SQL.
        hit = local_graph.search_nodes("Fe3O4", label="Catalyst", limit=1)
        key = hit.split("`")[1]
        for bad in ("sideways", "BOGUS", ""):
            out = local_graph.neighbors(key, direction=bad, limit=2)
            self.assertIn("Neighbors", out)

    def test_03e_sql_literal_semicolon_not_statement_break(self):
        # Semicolons inside string literals and comments are not multi-statement separators.
        out = local_graph.read_query("SELECT 'x;y' AS v", 1)
        self.assertIn("x;y", out)
        self.assertNotIn("one statement", out)
        out2 = local_graph.read_query("SELECT 'it''s; fine' AS v", 1)
        self.assertIn("it's; fine", out2)
        # A genuine second statement is still rejected.
        self.assertIn("one statement", local_graph.read_query("SELECT 1; SELECT 2", 1))

    def test_03f_legacy_db_without_fts_is_replaced(self):
        # Simulate an extracted DB from an older bundle (no FTS index): the next
        # ensure_graph() must rebuild from the shipped bundle instead of reusing it.
        import shutil
        import sqlite3
        legacy = Path(self._tmp) / "legacy" / "truthcross.sqlite"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._db, legacy)
        conn = sqlite3.connect(legacy)
        try:
            conn.execute("DROP TABLE node_fts")
            conn.commit()
        finally:
            conn.close()
        with mock.patch.object(local_graph, "db_path", return_value=legacy):
            self.assertTrue(local_graph.ensure_graph())
            check = sqlite3.connect(legacy)
            try:
                n = check.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE name='node_fts'").fetchone()[0]
            finally:
                check.close()
            self.assertEqual(n, 1)
            self.assertIn("[Paper]", local_graph.search_nodes("Makido", limit=2))
        shutil.rmtree(legacy.parent, ignore_errors=True)

    def test_03g_prompt_mentions_property_search(self):
        text = local_graph.prompt_section()
        self.assertIn("author", text)
        self.assertIn("DOI", text)

    def test_03h_flag_level(self):
        # Only graded A-D is FLAGGED; pending and severity E are REVIEW.
        self.assertEqual(local_graph._flag_level("A", "graded_by_arbiter"), "FLAGGED")
        self.assertEqual(local_graph._flag_level("D", "graded"), "FLAGGED")
        self.assertEqual(local_graph._flag_level("A", "pending"), "REVIEW")
        self.assertEqual(local_graph._flag_level("E", "graded_by_arbiter"), "REVIEW")

    def test_03i_search_marks_contested_nodes(self):
        # Some data nodes carry contradiction_refs; search must surface a ⚠ marker.
        import sqlite3
        c = sqlite3.connect(f"file:{self._db.as_posix()}?mode=ro", uri=True)
        row = c.execute("SELECT key FROM nodes WHERE label='Curve' AND "
                        "json_type(props,'$.contradiction_refs')='array' LIMIT 1").fetchone()
        c.close()
        self.assertIsNotNone(row, "expected at least one contested Curve in the bundle")
        # Search by the full key so the exact contested node is in the results.
        out = local_graph.search_nodes(row[0], label="Curve", limit=10)
        self.assertIn("⚠", out)
        self.assertIn("contradiction flags", out)

    def test_03j_node_detail_shows_caution(self):
        import sqlite3
        c = sqlite3.connect(f"file:{self._db.as_posix()}?mode=ro", uri=True)
        row = c.execute("SELECT key FROM nodes WHERE label='Curve' AND "
                        "json_type(props,'$.contradiction_refs')='array' LIMIT 1").fetchone()
        c.close()
        out = local_graph.node_detail(row[0])
        self.assertIn("DATA CAUTION", out)
        self.assertIn("ledger row", out)
        self.assertIn("disclose", out.lower())

    def test_03k_contradictions_three_inputs(self):
        import sqlite3, json as _j
        c = sqlite3.connect(f"file:{self._db.as_posix()}?mode=ro", uri=True)
        ckey = c.execute("SELECT key FROM nodes WHERE label='Curve' AND "
                         "json_type(props,'$.contradiction_refs')='array' LIMIT 1").fetchone()[0]
        cid = c.execute("SELECT key FROM nodes WHERE label='Contradiction' AND "
                        "json_type(props,'$.affected_keys')='array' LIMIT 1").fetchone()[0]
        pid = _j.loads(c.execute("SELECT props FROM nodes WHERE label='Contradiction' LIMIT 1").fetchone()[0])["paper_id"]
        c.close()
        for inp in (ckey, cid, pid):
            out = local_graph.contradictions(inp, limit=5)
            self.assertIn("contradiction", out.lower())
            self.assertNotIn("No contradictions found", out)
        # Bad key degrades gracefully
        self.assertIn("No contradictions found", local_graph.contradictions("does-not-exist-xyz"))


    def test_05b_sql_literal_not_false_positive(self):
        # A string literal containing a write-keyword must not be rejected.
        out = local_graph.read_query("SELECT name FROM nodes WHERE name LIKE '%create%' LIMIT 1", 1)
        self.assertNotIn("Write-operation", out)
        # Real write via a WITH ... INSERT is still blocked by the ro connection.
        out2 = local_graph.read_query(
            "WITH x AS (SELECT 1) INSERT INTO nodes(label,key,name,props) VALUES('X','x','x','{}')", 1)
        self.assertIn("readonly", out2)

    def test_05c_stats_cached(self):
        first = local_graph.stats()
        second = local_graph.stats()
        self.assertIs(first, second)  # identical object => cache hit, no full-table scan

    def test_04_node_detail_and_neighbors(self):
        hit = local_graph.search_nodes("Fe3O4", label="Catalyst", limit=1)
        self.assertIn("`", hit)
        key = hit.split("`")[1]
        detail = local_graph.node_detail(key)
        self.assertIn("Properties", detail)
        self.assertIn(f"key: `{key}`", detail)
        nb = local_graph.neighbors(key, limit=5)
        self.assertIn("Neighbors", nb)

    def test_05_read_only_sql(self):
        text = local_graph.read_query("SELECT label, COUNT(*) c FROM nodes GROUP BY label ORDER BY c DESC", 5)
        self.assertIn("label", text)
        self.assertIn("Catalyst", text)
        # Writes are rejected.
        self.assertIn("Only SELECT", local_graph.read_query("DELETE FROM nodes"))
        self.assertIn("Only SELECT", local_graph.read_query("UPDATE nodes SET name='x'"))
        self.assertIn("one statement", local_graph.read_query("SELECT 1; SELECT 2"))
        # json_extract on props works.
        self.assertIn("node", local_graph.read_query("SELECT json_extract(props,'$.catalyst_name') AS node "
                                                      "FROM nodes WHERE label='Catalyst' LIMIT 1"))

    def test_06_db_opened_read_only(self):
        # Even a direct write through a fresh connection must fail (mode=ro).
        import sqlite3
        with self.assertRaises(sqlite3.OperationalError):
            conn = sqlite3.connect(f"file:{self._db.as_posix()}?mode=ro", uri=True)
            try:
                conn.execute("DELETE FROM nodes")
                conn.commit()
            finally:
                conn.close()

    def test_07_tool_registered(self):
        from agent.tools import tools_registry, _exec_graph_local
        t = tools_registry["graph_local"]
        self.assertEqual(t.name, "graph_local")
        self.assertIn("schema", t.description)
        self.assertIn("sql", t.description)
        self.assertIn("contradictions", t.description)
        self.assertIn("DATA CAUTION", t.description)
        out = __import__("asyncio").run(_exec_graph_local(action="schema"))
        self.assertIn("TruthCross local graph", out)


if __name__ == "__main__":
    unittest.main()
