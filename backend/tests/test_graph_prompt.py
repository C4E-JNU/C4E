# -*- coding: utf-8 -*-
"""System-prompt accuracy for graph tools.

graph_query is dropped at runtime when Neo4j is unreachable; the system prompt
must then stop claiming it is available, otherwise the model tries to call a
tool that was not registered this session.
"""
import os
import sys
import unittest

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from agent.agent import _graph_capability_line  # noqa: E402


class TestGraphCapabilityLine(unittest.TestCase):
    def test_both_tools(self):
        line = _graph_capability_line(["graph_query", "graph_local"])
        self.assertIn("graph_query", line)
        self.assertIn("graph_local", line)
        self.assertIn("连不上时改用 graph_local", line)

    def test_only_local_after_neo4j_drop(self):
        # The regression case: graph_query removed, graph_local still usable.
        line = _graph_capability_line(["graph_local"])
        self.assertIn("graph_local", line)
        self.assertNotIn("graph_query（", line)
        self.assertNotIn("graph_query +", line)
        self.assertIn("未启用远端 graph_query", line)

    def test_only_remote(self):
        line = _graph_capability_line(["graph_query"])
        self.assertIn("graph_query", line)
        self.assertNotIn("graph_local", line)

    def test_no_graph_tools(self):
        line = _graph_capability_line([])
        self.assertIn("未启用图谱工具", line)
        self.assertNotIn("graph_local（", line)

    def test_none_safe(self):
        self.assertIn("未启用图谱工具", _graph_capability_line(None))

    def test_local_mentions_contradictions_and_disclosure(self):
        # The contested-data workflow must be advertised whenever graph_local is on.
        line = _graph_capability_line(["graph_local"])
        self.assertIn("contradictions", line)
        self.assertIn("存疑", line)
        self.assertIn("披露", line)
        line2 = _graph_capability_line(["graph_query", "graph_local"])
        self.assertIn("contradictions", line2)
        self.assertIn("披露", line2)


if __name__ == "__main__":
    unittest.main()
