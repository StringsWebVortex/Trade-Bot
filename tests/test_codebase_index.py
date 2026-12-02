"""Regression checks for the generated agent-scaffold navigation index."""
from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "audit/codebase_index.md"
GENERATOR = ROOT / "scripts/index.sh"


def test_codebase_index_documents_the_active_agent_scaffold() -> None:
    text = INDEX.read_text(encoding="utf-8")
    for marker in (
        "## Agent Scaffold and Control Plane",
        "StringsWebVortex/Trade-Bot",
        ".claude/settings.json",
        ".claude/hooks/pre_tool_use.py",
        "scripts/claude/validate_scaffold.py",
        "tests/claude/",
    ):
        assert marker in text


def test_codebase_index_has_no_stale_missing_hook_claims() -> None:
    text = INDEX.read_text(encoding="utf-8")
    assert "Documented pre-existing failures (CLAUDE.md)" not in text
    assert "pre_tool_use.py and _gh_contract.py missing" not in text


def test_index_generator_has_valid_bash_syntax_and_current_scaffold_map() -> None:
    result = subprocess.run(["bash", "-n", str(GENERATOR)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    script = GENERATOR.read_text(encoding="utf-8")
    assert "## Agent Scaffold and Control Plane" in script
    assert "Documented pre-existing failures (CLAUDE.md)" not in script
