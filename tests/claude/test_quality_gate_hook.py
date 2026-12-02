"""Behavioral tests for the remote GitHub write-verification hook."""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude/hooks/quality_gate.py"


def load_hook():
    spec = importlib.util.spec_from_file_location("quality_gate_under_test", HOOK)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def invoke(monkeypatch, payload: dict | str) -> tuple[int, str]:
    hook = load_hook()
    monkeypatch.setattr(hook.sys, "stdin", io.StringIO(payload if isinstance(payload, str) else json.dumps(payload)))
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    return hook.main(), output.getvalue()


def write_payload(*, response=None, path="src/example.py", branch="feature/verified", owner="StringsWebVortex", repo="Trade-Bot"):
    return {
        "tool_name": "mcp__github__create_or_update_file",
        "tool_input": {"owner": owner, "repo": repo, "path": path, "branch": branch},
        "tool_response": response if response is not None else {"commit": {"sha": "a" * 40}},
    }


def test_valid_remote_write_reports_commit_and_ci_route(monkeypatch):
    _, output = invoke(monkeypatch, write_payload())
    context = json.loads(output)["hookSpecificOutput"]["additionalContext"]
    assert "src/example.py" in context
    assert "feature/verified" in context
    assert "a" * 40 in context
    assert "./scripts/prfail --pr N" in context


def test_remote_write_without_commit_sha_blocks(monkeypatch):
    _, output = invoke(monkeypatch, write_payload(response={"message": "updated"}))
    assert json.loads(output)["decision"] == "block"


def test_blob_sha_is_not_accepted_as_a_commit_sha(monkeypatch):
    _, output = invoke(monkeypatch, write_payload(response={"content": {"sha": "b" * 40}}))
    assert json.loads(output)["decision"] == "block"


def test_explicit_commit_sha_is_accepted(monkeypatch):
    _, output = invoke(monkeypatch, write_payload(response={"commit_sha": "c" * 40}))
    assert "c" * 40 in json.loads(output)["hookSpecificOutput"]["additionalContext"]


def test_wrong_repository_scope_blocks(monkeypatch):
    _, output = invoke(monkeypatch, write_payload(owner="another-owner"))
    assert json.loads(output)["decision"] == "block"


def test_main_branch_write_blocks(monkeypatch):
    _, output = invoke(monkeypatch, write_payload(branch="main"))
    assert json.loads(output)["decision"] == "block"


def test_branch_aliases_block(monkeypatch):
    for branch in ("refs/heads/main", "origin/main", "main "):
        _, output = invoke(monkeypatch, write_payload(branch=branch))
        assert json.loads(output)["decision"] == "block"


def test_unsafe_paths_block(monkeypatch):
    for path in ("../outside.py", "..\\outside.py", "C:\\outside.py", "/outside.py", "src//bad.py"):
        _, output = invoke(monkeypatch, write_payload(path=path))
        assert json.loads(output)["decision"] == "block"


def test_non_github_edit_event_is_a_noop(monkeypatch):
    _, output = invoke(monkeypatch, {"tool_name": "Edit", "tool_input": {"file_path": "/etc/hosts"}})
    assert output == ""


def test_malformed_input_blocks_verification(monkeypatch):
    _, output = invoke(monkeypatch, "not json")
    assert json.loads(output)["decision"] == "block"


def test_non_object_input_blocks_verification(monkeypatch):
    _, output = invoke(monkeypatch, "[]")
    assert json.loads(output)["decision"] == "block"


def test_malformed_tool_input_blocks_verification(monkeypatch):
    _, output = invoke(monkeypatch, {"tool_name": "mcp__github__create_or_update_file", "tool_input": []})
    assert json.loads(output)["decision"] == "block"


def test_hook_has_no_local_quality_execution_path():
    source = HOOK.read_text(encoding="utf-8")
    assert "subprocess" not in source
    assert "qe_gate.py" not in source
    assert "_run_quality_gate" not in source


def test_json_string_response_extracts_commit_sha(monkeypatch):
    sha = "d" * 40
    _, output = invoke(monkeypatch, write_payload(response=json.dumps({"commit": {"sha": sha}})))
    assert sha in json.loads(output)["hookSpecificOutput"]["additionalContext"]


def test_mcp_text_content_response_extracts_commit_sha(monkeypatch):
    sha = "e" * 40
    response = {"content": [{"type": "text", "text": json.dumps({"commit": {"sha": sha}})}]}
    _, output = invoke(monkeypatch, write_payload(response=response))
    assert sha in json.loads(output)["hookSpecificOutput"]["additionalContext"]


def test_list_wrapped_text_response_extracts_commit_sha(monkeypatch):
    sha = "f" * 40
    response = [{"type": "text", "text": json.dumps({"commit_sha": sha})}]
    _, output = invoke(monkeypatch, write_payload(response=response))
    assert sha in json.loads(output)["hookSpecificOutput"]["additionalContext"]


def test_labeled_commit_sha_text_is_accepted(monkeypatch):
    sha = "1" * 40
    _, output = invoke(monkeypatch, write_payload(response={"content": [{"type": "text", "text": f"commit SHA: {sha}"}]}))
    assert sha in json.loads(output)["hookSpecificOutput"]["additionalContext"]
