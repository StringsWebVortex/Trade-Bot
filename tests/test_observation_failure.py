"""Tests for the PostToolUseFailure observation hook.

Decides:
  - GOV-057 — all model-visible tool observations cross the repository boundary
"""

import json
import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1]
HOOK = ROOT / ".claude" / "hooks" / "observation_failure.py"


def run_hook(error: str) -> dict:
    spec = importlib.util.spec_from_file_location("observation_failure_under_test", HOOK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.transform({"error": error})["hookSpecificOutput"]


def test_failure_hook_adds_compact_context_only():
    raw = "\n".join(["noise"] * 100 + ["ERROR: build failed", "detail"])
    output = run_hook(raw)
    context = output["additionalContext"]
    assert "ERROR: build failed" in context
    assert "cannot be replaced" in context
    assert context.count("\n") <= 3


def test_failure_hook_uses_top_level_error_field_only():
    output = run_hook("Exit code 1\nSyntaxError: bad input\n" + ("x" * 5000))
    assert "Exit code 1" in output["additionalContext"]
    assert len(output["additionalContext"]) < 1200
