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


def test_github_file_read_persists_body_and_sha(monkeypatch, tmp_path):
    gate = load_hook()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    event = {
        "tool_name": "mcp__github__get_file_contents",
        "tool_input": {"path": "src/example.py", "ref": "feature/evidence"},
        "tool_response": {"content": "value = 42\n", "sha": "blob-sha-123"},
    }
    gate.transform(event)
    store = gate.ghc.BlobStore(tmp_path / ".claude/.hook-state/gh_blobs")
    assert store.get("src/example.py", "feature/evidence") == {
        "body": "value = 42\n",
        "sha": "blob-sha-123",
    }


def test_json_file_body_is_not_mistaken_for_response_envelope(monkeypatch, tmp_path):
    gate = load_hook()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    body = '{"enabled": true, "limit": 80}'
    event = {
        "tool_name": "mcp__github__get_file_contents",
        "tool_input": {"path": "config/example.json", "ref": "main"},
        "tool_response": {"content": body, "sha": "json-sha"},
    }
    gate.transform(event)
    stored = gate.ghc.BlobStore(tmp_path / ".claude/.hook-state/gh_blobs").get("config/example.json", "main")
    assert stored == {"body": body, "sha": "json-sha"}


def test_missing_sha_does_not_create_write_evidence(monkeypatch, tmp_path):
    gate = load_hook()
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    event = {
        "tool_name": "mcp__github__get_file_contents",
        "tool_input": {"path": "src/example.py", "ref": "feature/evidence"},
        "tool_response": {"content": "value = 42\n"},
    }
    gate.transform(event)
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
