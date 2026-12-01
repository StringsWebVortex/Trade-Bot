"""Tests for the universal PostToolUseFailure observation adapter."""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude/hooks/observation_failure.py"


def load_hook():
    spec = importlib.util.spec_from_file_location("observation_failure_under_test", HOOK)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_failure_context_keeps_native_failure_and_caps_lines():
    hook = load_hook()
    raw = "\n".join(["noise"] * 20 + ["ERROR: build failed", "Traceback: detail", "Exit code 1"] + ["tail"] * 20)
    result = hook.transform({"error": raw})["hookSpecificOutput"]["additionalContext"]
    assert "ERROR: build failed" in result
    assert "Traceback: detail" in result
    assert "native failure record cannot be replaced" in result
    assert len(result.splitlines()) <= 4


def test_non_string_failure_is_serialized_safely():
    hook = load_hook()
    result = hook.transform({"error": {"message": "failed"}})["hookSpecificOutput"]["additionalContext"]
    assert "message" in result
    assert "native failure record cannot be replaced" in result


def test_failure_hook_malformed_payload_preserves_native_failure(monkeypatch):
    hook = load_hook()
    monkeypatch.setattr(hook.sys, "stdin", io.StringIO("{"))
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    hook.main()
    result = json.loads(output.getvalue())["hookSpecificOutput"]["additionalContext"]
    assert "native failure record preserved" in result
