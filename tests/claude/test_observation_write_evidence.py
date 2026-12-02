"""Tests for the fetched-file evidence handoff between observation and writes."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude/hooks/observation_gate.py"


def load_hook():
    spec = importlib.util.spec_from_file_location("observation_gate_evidence_under_test", HOOK)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def bounded_tool_input(monkeypatch, tmp_path, path: str, ref: str) -> dict:
    pretool = load_pretool()
    monkeypatch.setattr(pretool, "ROOT", tmp_path)
    decision = pretool._route_github_tool(
        "get_file_contents",
        {
            "owner": "StringsWebVortex",
            "repo": "Trade-Bot",
            "path": path,
            "ref": ref,
            "tb_lines": "1-100",
        },
        strict=True,
    )
    assert decision["permissionDecision"] == "allow"
    return decision["updatedInput"]


def test_github_file_read_persists_body_and_sha(monkeypatch, tmp_path):
    gate = load_hook()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    event = {
        "tool_name": "mcp__github__get_file_contents",
        "tool_input": bounded_tool_input(monkeypatch, tmp_path, "src/example.py", "feature/evidence"),
        "tool_response": {"content": "value = 42\n", "sha": "a" * 40},
    }
    gate.transform(event)
    store = gate.ghc.BlobStore(tmp_path / ".claude/.hook-state/gh_blobs")
    assert store.get("src/example.py", "feature/evidence") == {
        "body": "value = 42\n",
        "sha": "a" * 40,
    }


def test_json_file_body_is_not_mistaken_for_response_envelope(monkeypatch, tmp_path):
    gate = load_hook()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    body = '{"enabled": true, "limit": 80}'
    event = {
        "tool_name": "mcp__github__get_file_contents",
        "tool_input": bounded_tool_input(monkeypatch, tmp_path, "config/example.json", "main"),
        "tool_response": {"content": body, "sha": "b" * 40},
    }
    gate.transform(event)
    stored = gate.ghc.BlobStore(tmp_path / ".claude/.hook-state/gh_blobs").get("config/example.json", "main")
    assert stored == {"body": body, "sha": "b" * 40}


def test_missing_sha_does_not_create_write_evidence(monkeypatch, tmp_path):
    gate = load_hook()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    event = {
        "tool_name": "mcp__github__get_file_contents",
        "tool_input": bounded_tool_input(monkeypatch, tmp_path, "src/example.py", "feature/evidence"),
        "tool_response": {"content": "value = 42\n"},
    }
    result = gate.transform(event)
    assert "no blob SHA" in result["hookSpecificOutput"]["updatedToolOutput"]
    assert "value = 42" not in result["hookSpecificOutput"]["updatedToolOutput"]
    store = gate.ghc.BlobStore(tmp_path / ".claude/.hook-state/gh_blobs")
    assert store.get("src/example.py", "feature/evidence") is None


def test_parent_traversal_path_does_not_create_evidence(monkeypatch, tmp_path):
    gate = load_hook()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    event = {
        "tool_name": "mcp__github__get_file_contents",
        "tool_input": {"path": "../secret.txt", "ref": "main"},
        "tool_response": {"content": "secret", "sha": "secret-sha"},
    }
    gate.transform(event)
    store = gate.ghc.BlobStore(tmp_path / ".claude/.hook-state/gh_blobs")
    assert store.get("../secret.txt", "main") is None


def test_unrelated_tool_does_not_create_write_evidence(monkeypatch, tmp_path):
    gate = load_hook()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    gate.transform(
        {
            "tool_name": "mcp__github__search_code",
            "tool_input": {"query": "foo", "repository_name": "owner/repo"},
            "tool_response": {"content": "matches"},
        }
    )
    assert not (tmp_path / ".claude/.hook-state/gh_blobs").exists()


def test_pretool_target_is_handed_to_posttool_and_full_blob_is_retained(monkeypatch, tmp_path):
    import importlib.util

    pretool_path = ROOT / ".claude/hooks/pre_tool_use.py"
    spec = importlib.util.spec_from_file_location("pre_tool_target_handoff", pretool_path)
    pretool = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(pretool)
    gate = load_hook()
    monkeypatch.setattr(pretool, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    tool_input = {
        "owner": "StringsWebVortex",
        "repo": "Trade-Bot",
        "path": "src/example.py",
        "ref": "feature/target",
        "tb_lines": "2-3",
    }
    decision = pretool._route_github_tool("get_file_contents", tool_input, strict=True)
    assert decision["permissionDecision"] == "allow"
    assert "tb_lines" not in decision["updatedInput"]
    result = gate.transform(
        {
            "tool_name": "mcp__github__get_file_contents",
            "tool_input": decision["updatedInput"],
            "tool_response": {"content": "a\nb\nc\nd\n", "sha": "c" * 40},
        }
    )
    block = result["hookSpecificOutput"]["updatedToolOutput"]
    assert block == "2| b\n3| c"
    store = gate.ghc.BlobStore(tmp_path / ".claude/.hook-state/gh_blobs")
    assert store.get("src/example.py", "feature/target") == {
        "body": "a\nb\nc\nd\n",
        "sha": "c" * 40,
    }


def test_github_read_without_handoff_withholds_full_file(monkeypatch, tmp_path):
    gate = load_hook()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    result = gate.transform(
        {
            "tool_name": "mcp__github__get_file_contents",
            "tool_input": {"path": "src/example.py", "ref": "main"},
            "tool_response": {"content": "secret full file", "sha": "blob"},
        }
    )
    assert "bounded read target missing" in result["hookSpecificOutput"]["updatedToolOutput"]
    store = gate.ghc.BlobStore(tmp_path / ".claude/.hook-state/gh_blobs")
    assert store.get("src/example.py", "main") is None


def load_pretool():
    import importlib.util

    path = ROOT / ".claude/hooks/pre_tool_use.py"
    spec = importlib.util.spec_from_file_location("pre_tool_write_evidence_under_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def seed_fetched_blob(pretool, gate, tmp_path, branch: str = "feature/evidence") -> None:
    pretool.ROOT = tmp_path
    gate.ROOT = tmp_path
    tool_input = {
        "owner": "StringsWebVortex",
        "repo": "Trade-Bot",
        "path": "src/example.py",
        "ref": branch,
        "tb_lines": "1-1",
    }
    decision = pretool._route_github_tool("get_file_contents", tool_input, strict=True)
    assert decision["permissionDecision"] == "allow"
    gate.transform(
        {
            "tool_name": "mcp__github__get_file_contents",
            "tool_input": decision["updatedInput"],
            "tool_response": {"content": "value = 42\\n", "sha": "d" * 40},
        }
    )


def test_existing_file_write_requires_exact_fetched_sha(monkeypatch, tmp_path):
    gate = load_hook()
    pretool = load_pretool()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(pretool, "ROOT", tmp_path)
    seed_fetched_blob(pretool, gate, tmp_path)
    valid = pretool._route_write(
        {
            "repository_full_name": "StringsWebVortex/Trade-Bot",
            "branch": "feature/evidence",
            "path": "src/example.py",
            "content": "value = 43\\n",
            "sha": "d" * 40,
        }
    )
    assert valid["permissionDecision"] == "allow"
    invalid = pretool._route_write(
        {
            "repository_full_name": "StringsWebVortex/Trade-Bot",
            "branch": "feature/evidence",
            "path": "src/example.py",
            "content": "value = 44\\n",
            "sha": "e" * 40,
        }
    )
    assert invalid["permissionDecision"] == "deny"
    assert "exactly match" in invalid["permissionDecisionReason"]


def test_existing_file_write_rejects_sha_from_another_branch(monkeypatch, tmp_path):
    gate = load_hook()
    pretool = load_pretool()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(pretool, "ROOT", tmp_path)
    seed_fetched_blob(pretool, gate, tmp_path, branch="feature/read")
    decision = pretool._route_write(
        {
            "repository_full_name": "StringsWebVortex/Trade-Bot",
            "branch": "feature/write",
            "path": "src/example.py",
            "content": "value = 43\\n",
            "sha": "d" * 40,
        }
    )
    assert decision["permissionDecision"] == "deny"
    assert "never fetched" in decision["permissionDecisionReason"]


def test_new_file_creation_without_sha_is_allowed(monkeypatch, tmp_path):
    pretool = load_pretool()
    monkeypatch.setattr(pretool, "ROOT", tmp_path)
    decision = pretool._route_write(
        {
            "repository_full_name": "StringsWebVortex/Trade-Bot",
            "branch": "feature/new-file",
            "path": "src/new_module.py",
            "content": "value = 42\\n",
            "message": "add new module",
        }
    )
    assert decision["permissionDecision"] == "allow"


def test_non_hex_blob_sha_is_withheld(monkeypatch, tmp_path):
    gate = load_hook()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    event = {
        "tool_name": "mcp__github__get_file_contents",
        "tool_input": bounded_tool_input(monkeypatch, tmp_path, "src/example.py", "feature/evidence"),
        "tool_response": {"content": "value = 42\n", "sha": "not-a-github-sha"},
    }
    result = gate.transform(event)
    assert "could not be stored" in result["hookSpecificOutput"]["updatedToolOutput"]
    assert "value = 42" not in result["hookSpecificOutput"]["updatedToolOutput"]
    store = gate.ghc.BlobStore(tmp_path / ".claude/.hook-state/gh_blobs")
    assert store.get("src/example.py", "feature/evidence") is None
