# -*- coding: utf-8 -*-
"""Subagent profile writer — lets the main agent generate new agent profiles on disk.

Companion to ``skill_tools.skill_write``: that tool creates skills, this one creates
subagents under ``backend/agents/<name>/`` (``agent.json`` + ``system.md`` and optional
private ``skills/`` or ``tools/`` files).

Design notes
------------
* ``agent.profiles.load_profiles()`` rescans ``backend/agents/*/agent.json`` on every
  dispatch, so a generated profile becomes usable immediately without a backend restart.
* The public tool is deliberately narrow: only kebab-case names, no path traversal, and
  a strict allowlist of writable relative files. Overwriting requires ``overwrite=True``.
* This is a write tool (like ``skill_write``): the cloud role policy gates it, and the
  system prompt tells the agent to confirm with the user before generating subagents.
"""
import json
import os
import re

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")
_ALLOWED_FILES = {
    "agent.json", "system.md",
    "skills/SKILL.md", "skills/index.json",
    "tools/README.md",
}
_MAX_FILE_CHARS = 200_000


def _agents_root() -> str:
    # backend/tools/agent_tools.py -> backend/agents/
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "agents"))


def _check_target(name: str, file_path: str):
    """Return (skill_dir, absolute target) or (None, error message)."""
    name = (name or "").strip()
    file_path = (file_path or "").strip().replace("\\", "/") or "system.md"
    if not _NAME_RE.match(name):
        return None, ("Invalid subagent name. Use lowercase ASCII letters, digits and hyphens "
                      "(2-49 chars), starting with a letter or digit.")
    if file_path not in _ALLOWED_FILES:
        return None, ("File not allowed: %s. Writable files: %s"
                      % (file_path, ", ".join(sorted(_ALLOWED_FILES))))
    root = _agents_root()
    d = os.path.join(root, name)
    target = os.path.normpath(os.path.join(d, file_path))
    if not target.startswith(os.path.normpath(d) + os.sep):
        return None, "Path traversal is not allowed."
    return d, target


def list_subagent_templates() -> str:
    """Describe the on-disk exemplar profiles the agent should read before generating."""
    root = _agents_root()
    names = []
    try:
        for entry in sorted(os.listdir(root)):
            if entry.startswith("fenton-") and os.path.isfile(os.path.join(root, entry, "agent.json")):
                names.append(entry)
    except OSError:
        pass
    return json.dumps({
        "exemplars": names,
        "exemplar_skill": "skills/fenton-multiagent-mining/SKILL.md",
        "builder_skill": "skills/mining-workflow-builder/SKILL.md",
        "writable_files": sorted(_ALLOWED_FILES),
    }, ensure_ascii=False, indent=2)


async def subagent_profile_write(name: str, file_path: str, content: str,
                                 overwrite: bool = False, validate_json: bool = True) -> str:
    """Create or update one file of a subagent profile.

    Args:
        name: kebab-case profile name, becomes backend/agents/<name>/
        file_path: one of agent.json, system.md, skills/SKILL.md, skills/index.json,
                   tools/README.md
        content: full file content
        overwrite: must be true to replace an existing file
        validate_json: validate agent.json / skills/index.json before writing
    """
    d, target = _check_target(name, file_path)
    if d is None:
        return json.dumps({"status": "error", "error": target}, ensure_ascii=False)
    if not isinstance(content, str) or not content:
        return json.dumps({"status": "error", "error": "content must be a non-empty string"},
                          ensure_ascii=False)
    if len(content) > _MAX_FILE_CHARS:
        return json.dumps({"status": "error",
                           "error": "content too long (%d > %d chars); split into several files"
                                    % (len(content), _MAX_FILE_CHARS)}, ensure_ascii=False)
    if os.path.exists(target) and not overwrite:
        return json.dumps({"status": "error",
                           "error": "file already exists; set overwrite=True to replace",
                           "file": file_path}, ensure_ascii=False)
    if validate_json and file_path.endswith(".json"):
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as e:
            return json.dumps({"status": "error", "error": "invalid JSON: %s" % e},
                              ensure_ascii=False)
        if not isinstance(parsed, dict):
            return json.dumps({"status": "error", "error": "JSON root must be an object"},
                              ensure_ascii=False)
        if file_path == "agent.json":
            # Fail early on a profile that would be ignored or mis-loaded.
            tools = parsed.get("tools")
            if tools is not None and not isinstance(tools, list):
                return json.dumps({"status": "error",
                                   "error": "agent.json 'tools' must be a list or omitted"},
                                  ensure_ascii=False)
            skills = parsed.get("skills")
            if skills is not None and not isinstance(skills, list):
                return json.dumps({"status": "error",
                                   "error": "agent.json 'skills' must be a list or omitted"},
                                  ensure_ascii=False)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as f:
        f.write(content)
    return json.dumps({"status": "ok", "name": name, "file": file_path,
                       "path": os.path.relpath(target, os.path.dirname(_agents_root())),
                       "note": "profile is loaded dynamically; no backend restart needed"},
                      ensure_ascii=False)
