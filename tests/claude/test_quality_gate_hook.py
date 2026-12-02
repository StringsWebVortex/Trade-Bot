"""Behavioral tests for GitHub write verification and fail-closed hook handling."""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude/hooks/quality_gate.py"


def load_hook():
    spec = importlib.util.spec_from_file_location("quality_gate_under_test", HOOK)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def invoke(monkeypatch, payload: str | dict) -> tuple[int, str]:
    hook = load_hook()
    monkeypatch.setattr(hook.sys, "stdin", io.StringIO(payload if isinstance(payload, str) else json.dumps(payload)))
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    return hook.main(), output.getvalue()


def test_remote_write_requires_and_reports_commit_sha(monkeypatch):
    sha = "a" * 40
    _, output = invoke(monkeypatch, {
        "tool_name": "mcp__github__create_or_update_file",
        "tool_input": {"path": "src/example.py", "branch": "feature/verified"},
        "tool_response": {"commit": {"sha": sha}},
    })
    context = json.loads(output)["hookSpecificOutput"]["additionalContext"]
    assert "src/example.py" in context
    assert "feature/verified" in context
    assert sha in context
    assert "./scripts/prfail --pr N" in context


def test_remote_write_without_commit_sha_blocks(monkeypatch):
    _, output = invoke(monkeypatch, {
        "tool_name": "mcp__github__create_or_update_file",
        "tool_input": {"path": "src/example.py", "branch": "feature/verified"},
        "tool_response": {"message": "updated"},
    })
    assert json.loads(output)["decision"] == "block"


@pytest.mark.parametrize("branch", ["main", "master", "refs/heads/main", "origin/main", "main ", ""])
def test_remote_write_rejects_non_feature_branches(monkeypatch, branch):
    _, output = invoke(monkeypatch, {
        "tool_name": "mcp__github__create_or_update_file",
        "tool_input": {"path": "src/example.py", "branch": branch},
        "tool_response": {"commit": {"sha": "b" * 40}},
    })
    assert json.loads(output)["decision"] == "block"


@pytest.mark.parametrize("path", ["", "../outside.py", "..\\outside.py", "C:\\outside.py", "/outside.py", "src\\example.py"])
def test_remote_write_rejects_unsafe_paths(monkeypatch, path):
    _, output = invoke(monkeypatch, {
        "tool_name": "mcp__github__create_or_update_file",
        "tool_input": {"path": path, "branch": "feature/verified"},
        "tool_response": {"commit": {"sha": "c" * 40}},
    })
    assert json.loads(output)["decision"] == "block"


def test_remote_write_rejects_missing_tool_input(monkeypatch):
    _, output = invoke(monkeypatch, {
        "tool_name": "mcp__github__create_or_update_file",
        "tool_input": None,
        "tool_response": {"commit": {"sha": "d" * 40}},
    })
    assert json.loads(output)["decision"] == "block"


def test_remote_write_rejects_malformed_tool_response(monkeypatch):
    _, output = invoke(monkeypatch, {
        "tool_name": "mcp__github__create_or_update_file",
        "tool_input": {"path": "src/example.py", "branch": "feature/verified"},
        "tool_response": [],
    })
    assert json.loads(output)["decision"] == "block"


def test_remote_write_extracts_nested_sha_from_json_text(monkeypatch):
    sha = "e" * 40
    _, output = invoke(monkeypatch, {
        "tool_name": "mcp__github__create_or_update_file",
        "tool_input": {"path": "src/example.py", "branch": "feature/verified"},
        "tool_response": json.dumps({"result": {"commit": {"sha": sha}}}),
    })
    assert sha in json.loads(output)["hookSpecificOutput"]["additionalContext"]


def test_remote_write_rejects_malformed_sha(monkeypatch):
    _, output = invoke(monkeypatch, {
        "tool_name": "mcp__github__create_or_update_file",
        "tool_input": {"path": "src/example.py", "branch": "feature/verified"},
        "tool_response": {"commit": {"sha": "not-a-commit"}},
    })
    assert json.loads(output)["decision"] == "block"


@pytest.mark.parametrize("tool_name", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
def test_native_file_edit_tools_are_blocked(monkeypatch, tool_name):
    _, output = invoke(monkeypatch, {"tool_name": tool_name, "tool_input": {"file_path": "src/example.py"}})
    decision = json.loads(output)
    assert decision["decision"] == "block"
    assert "GitHub write route" in decision["reason"]


@pytest.mark.parametrize("tool_name", ["Read", "Grep", "Bash", "mcp__github__get_file_contents"])
def test_non_write_tools_are_a_noop(monkeypatch, tool_name):
    _, output = invoke(monkeypatch, {"tool_name": tool_name, "tool_input": {}})
    assert output == ""


@pytest.mark.parametrize("payload", ["{", "not json", ""])
def test_malformed_hook_input_fails_closed(monkeypatch, payload):
    _, output = invoke(monkeypatch, payload)
    decision = json.loads(output)
    assert decision["decision"] == "block"
    assert "malformed hook input" in decision["reason"]


@pytest.mark.parametrize("payload", ["[]", "null", "42"])
def test_non_object_hook_input_fails_closed(monkeypatch, payload):
    _, output = invoke(monkeypatch, payload)
    decision = json.loads(output)
    assert decision["decision"] == "block"
    assert "JSON object" in decision["reason"]


def test_missing_tool_name_is_a_noop(monkeypatch):
    _, output = invoke(monkeypatch, {"tool_input": {}})
    assert output == ""
