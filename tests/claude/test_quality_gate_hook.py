"""Behavioral tests for the blocking PostToolUse quality-gate adapter."""
from __future__ import annotations

import importlib.util
import io
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude/hooks/quality_gate.py"


def load_hook():
    spec = importlib.util.spec_from_file_location("quality_gate_under_test", HOOK)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def invoke(monkeypatch, tmp_path: Path, payload: dict | str, run_result=None) -> tuple[int, str]:
    hook = load_hook()
    target = tmp_path / "src/example.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("value = 1\n", encoding="utf-8")
    gate = tmp_path / ".claude/skills/quality-engineering/scripts/qe_gate.py"
    gate.parent.mkdir(parents=True, exist_ok=True)
    gate.write_text("# test gate\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(hook.sys, "stdin", io.StringIO(payload if isinstance(payload, str) else json.dumps(payload)))
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    if run_result is not None:
        monkeypatch.setattr(hook.subprocess, "run", lambda *args, **kwargs: run_result)
    return hook.main(), output.getvalue()


def test_successful_blocking_gates_emit_no_decision(monkeypatch, tmp_path):
    result = SimpleNamespace(
        returncode=0,
        stdout=json.dumps({"results": [{"id": "gate-scaffold-contract", "blocking": True, "passed": True}]}),
        stderr="",
    )
    _, output = invoke(monkeypatch, tmp_path, {"tool_input": {"file_path": "src/example.py"}}, result)
    assert output == ""


def test_failed_blocking_gate_blocks_the_turn(monkeypatch, tmp_path):
    result = SimpleNamespace(
        returncode=1,
        stdout=json.dumps(
            {
                "results": [
                    {
                        "id": "gate-scaffold-contract",
                        "blocking": True,
                        "passed": False,
                        "detail": "2 violations",
                        "findings": ["PreToolUse is missing"],
                    }
                ]
            }
        ),
        stderr="",
    )
    _, output = invoke(monkeypatch, tmp_path, {"tool_input": {"file_path": "src/example.py"}}, result)
    decision = json.loads(output)
    assert decision["decision"] == "block"
    assert "gate-scaffold-contract" in decision["reason"]
    assert "PreToolUse is missing" in decision["reason"]


def test_nonblocking_gate_failure_does_not_block(monkeypatch, tmp_path):
    result = SimpleNamespace(
        returncode=0,
        stdout=json.dumps({"results": [{"id": "advisory", "blocking": False, "passed": False}]}),
        stderr="",
    )
    _, output = invoke(monkeypatch, tmp_path, {"tool_input": {"file_path": "src/example.py"}}, result)
    assert output == ""


@pytest.mark.parametrize("stdout", ["", "not-json", "[]"])
def test_unverifiable_gate_output_blocks(monkeypatch, tmp_path, stdout):
    result = SimpleNamespace(returncode=0, stdout=stdout, stderr="gate output missing")
    _, output = invoke(monkeypatch, tmp_path, {"tool_input": {"file_path": "src/example.py"}}, result)
    decision = json.loads(output)
    assert decision["decision"] == "block"
    assert "cannot be verified" in decision["reason"] or "non-object" in decision["reason"]


def test_timeout_blocks(monkeypatch, tmp_path):
    hook = load_hook()
    target = tmp_path / "src/example.py"
    target.parent.mkdir(parents=True)
    target.write_text("x=1\n", encoding="utf-8")
    gate = tmp_path / ".claude/skills/quality-engineering/scripts/qe_gate.py"
    gate.parent.mkdir(parents=True, exist_ok=True)
    gate.write_text("# test gate\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(hook.sys, "stdin", io.StringIO(json.dumps({"tool_input": {"file_path": str(target)}})))
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(hook.subprocess, "run", timeout)
    hook.main()
    assert json.loads(output.getvalue())["decision"] == "block"


def test_malformed_hook_payload_blocks(monkeypatch, tmp_path):
    _, output = invoke(monkeypatch, tmp_path, "{")
    decision = json.loads(output)
    assert decision["decision"] == "block"
    assert "malformed hook input" in decision["reason"]


def test_missing_file_path_is_a_noop(monkeypatch, tmp_path):
    hook = load_hook()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr(hook.sys, "stdin", io.StringIO('{"tool_input":{}}'))
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    hook.main()
    assert output.getvalue() == ""


def test_outside_repository_path_blocks(monkeypatch, tmp_path):
    hook = load_hook()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    outside = tmp_path.parent / "outside.py"
    monkeypatch.setattr(hook.sys, "stdin", io.StringIO(json.dumps({"tool_input": {"file_path": str(outside)}})))
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    hook.main()
    assert json.loads(output.getvalue())["decision"] == "block"


def test_missing_gate_runner_blocks(monkeypatch, tmp_path):
    hook = load_hook()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    target = tmp_path / "src/example.py"
    target.parent.mkdir(parents=True)
    target.write_text("x=1\n", encoding="utf-8")
    monkeypatch.setattr(hook.sys, "stdin", io.StringIO(json.dumps({"tool_input": {"file_path": str(target)}})))
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    hook.main()
    assert "gate runner is missing" in json.loads(output.getvalue())["reason"]

def test_remote_github_write_requires_and_reports_commit_sha(monkeypatch):
    hook = load_hook()
    monkeypatch.setattr(
        hook.sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "tool_name": "mcp__github__create_or_update_file",
                    "tool_input": {"path": "src/example.py", "branch": "feature/verified"},
                    "tool_response": {"commit": {"sha": "a" * 40}},
                }
            )
        ),
    )
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    hook.main()
    result = json.loads(output.getvalue())["hookSpecificOutput"]["additionalContext"]
    assert "src/example.py" in result
    assert "feature/verified" in result
    assert "a" * 40 in result
    assert "./scripts/prfail --pr N" in result


def test_remote_github_write_without_commit_sha_blocks(monkeypatch):
    hook = load_hook()
    monkeypatch.setattr(
        hook.sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "tool_name": "mcp__github__create_or_update_file",
                    "tool_input": {"path": "src/example.py", "branch": "feature/verified"},
                    "tool_response": {"message": "updated"},
                }
            )
        ),
    )
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    hook.main()
    assert json.loads(output.getvalue())["decision"] == "block"


def test_remote_github_write_to_main_is_rejected(monkeypatch):
    hook = load_hook()
    monkeypatch.setattr(
        hook.sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "tool_name": "mcp__github__create_or_update_file",
                    "tool_input": {"path": "src/example.py", "branch": "main"},
                    "tool_response": {"commit": {"sha": "b" * 40}},
                }
            )
        ),
    )
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    hook.main()
    assert json.loads(output.getvalue())["decision"] == "block"


@pytest.mark.parametrize("branch", ["refs/heads/main", "origin/main", "main "])
def test_remote_github_write_to_protected_branch_alias_is_rejected(monkeypatch, branch):
    hook = load_hook()
    monkeypatch.setattr(
        hook.sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "tool_name": "mcp__github__create_or_update_file",
                    "tool_input": {"path": "src/example.py", "branch": branch},
                    "tool_response": {"commit": {"sha": "d" * 40}},
                }
            )
        ),
    )
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    hook.main()
    assert json.loads(output.getvalue())["decision"] == "block"


@pytest.mark.parametrize("path", ["..\\\\outside.py", "C:\\\\outside.py", "/outside.py"])
def test_remote_github_write_rejects_cross_platform_paths(monkeypatch, path):
    hook = load_hook()
    monkeypatch.setattr(
        hook.sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "tool_name": "mcp__github__create_or_update_file",
                    "tool_input": {"path": path, "branch": "feature/verified"},
                    "tool_response": {"commit": {"sha": "e" * 40}},
                }
            )
        ),
    )
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    hook.main()
    assert json.loads(output.getvalue())["decision"] == "block"


def test_remote_github_write_rejects_traversal_path(monkeypatch):
    hook = load_hook()
    monkeypatch.setattr(
        hook.sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "tool_name": "mcp__github__create_or_update_file",
                    "tool_input": {"path": "../outside.py", "branch": "feature/verified"},
                    "tool_response": {"commit": {"sha": "c" * 40}},
                }
            )
        ),
    )
    output = io.StringIO()
    monkeypatch.setattr(hook.sys, "stdout", output)
    hook.main()
    assert json.loads(output.getvalue())["decision"] == "block"
