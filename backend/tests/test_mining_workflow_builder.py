# -*- coding: utf-8 -*-
"""Tests for the workflow-builder skill and the subagent generation tool."""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parent.parent
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))


class SkillPackageTests(unittest.TestCase):
    def test_skill_files_exist_and_well_formed(self):
        d = ROOT / "skills" / "mining-workflow-builder"
        self.assertTrue((d / "SKILL.md").is_file())
        self.assertTrue((d / "references" / "exemplar-map.md").is_file())
        self.assertTrue((d / "references" / "templates.md").is_file())
        head = (d / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(head.startswith("---\n"))
        self.assertIn("name: mining-workflow-builder", head)
        self.assertIn("description:", head)
        self.assertIn("version:", head)
        self.assertIn("fenton-multiagent-mining", head)
        self.assertIn("subagent_profile_write", head)
        # Hard principles that must survive future edits
        for token in ("multi-source", "source", "unit", "cross-verif", "subagent"):
            self.assertIn(token, head.lower())

    def test_registered_in_index(self):
        data = json.loads((ROOT / "skills" / "index.json").read_text(encoding="utf-8"))
        names = [s.get("name") for s in data.get("skills", [])]
        self.assertIn("mining-workflow-builder", names)
        entry = next(s for s in data["skills"] if s["name"] == "mining-workflow-builder")
        self.assertTrue(entry.get("description"))
        self.assertTrue(entry.get("version"))

    def test_templates_reference_exemplar_files(self):
        m = (ROOT / "skills" / "mining-workflow-builder" / "references" / "exemplar-map.md").read_text(encoding="utf-8")
        for token in ("SKILL.md", "system.md", "agent.json", "step10_graph_export.py",
                      "矛盾分类规范.md", "fenton-arbiter"):
            self.assertIn(token, m)


class SubagentToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="subagent-tool-")
        self.root = Path(self.tmp.name) / "agents"
        self.root.mkdir()
        self.patcher = mock.patch("tools.agent_tools._agents_root", return_value=str(self.root))
        self.patcher.start()
        from tools import agent_tools
        self.mod = agent_tools

    def tearDown(self):
        self.patcher.stop()
        self.tmp.cleanup()

    def _write(self, name="demo-screener", path="system.md", content="You are a screener.", **kw):
        return json.loads(asyncio.run(self.mod.subagent_profile_write(name, path, content, **kw)))

    def test_create_and_overwrite_guard(self):
        r = self._write()
        self.assertEqual(r["status"], "ok")
        self.assertTrue((self.root / "demo-screener" / "system.md").is_file())
        r2 = self._write()
        self.assertEqual(r2["status"], "error")
        self.assertIn("overwrite", r2["error"])
        r3 = self._write(overwrite=True)
        self.assertEqual(r3["status"], "ok")

    def test_name_validation(self):
        for bad in ("../evil", "Has Space", "UPPER", "a", "x" * 60, "foo/bar"):
            r = self._write(name=bad)
            self.assertEqual(r["status"], "error", bad)
        self.assertFalse((self.root / "evil").exists())

    def test_allowed_files_only(self):
        r = self._write(path="../../outside.txt")
        self.assertEqual(r["status"], "error")
        r = self._write(path="agent.json", content=json.dumps({"title": "T", "tools": []}))
        self.assertEqual(r["status"], "ok")
        self.assertTrue((self.root / "demo-screener" / "agent.json").is_file())

    def test_json_validation(self):
        r = self._write(path="agent.json", content="{bad json")
        self.assertEqual(r["status"], "error")
        self.assertIn("invalid JSON", r["error"])
        r = self._write(path="agent.json", content='{"tools": "not-a-list"}')
        self.assertEqual(r["status"], "error")
        self.assertIn("tools", r["error"])

    def test_list_templates(self):
        (self.root / "fenton-demo").mkdir()
        (self.root / "fenton-demo" / "agent.json").write_text("{}", encoding="utf-8")
        data = json.loads(self.mod.list_subagent_templates())
        self.assertIn("fenton-demo", data["exemplars"])
        self.assertIn("agent.json", data["writable_files"])

    def test_tool_registered(self):
        from agent.tools import tools_registry
        self.assertIn("subagent_profile_write", tools_registry)
        self.assertIn("list_subagent_templates", tools_registry)


if __name__ == "__main__":
    unittest.main()
