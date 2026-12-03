"""Permanent contract for the universal observation boundary.

Decides:
  - REG-0024 — local checks are CI-only; prfail is the report route and the patcher is SHA-bound
  - GOV-057 — every model-visible tool observation crosses the repository boundary
"""

from __future__ import annotations

import importlib.util
import io
import json
import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PRE = ROOT / ".claude" / "hooks" / "pre_tool_use.py"
GATE = ROOT / ".claude" / "hooks" / "observation_gate.py"
OBSERVATION = GATE
FAILURE = ROOT / ".claude" / "hooks" / "observation_failure.py"
CONFIG = ROOT / "config" / "observation_boundary.json"
SETTINGS = ROOT / ".claude" / "settings.json"


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_settings_route_every_success_and_failure_through_universal_hooks():
    settings = json.loads(SETTINGS.read_text())
    assert any(
        e.get("matcher") == "*" and any("pre_tool_use.py" in h["command"] for h in e["hooks"])
        for e in settings["hooks"]["PreToolUse"]
    )
    assert any(
        e.get("matcher") == "*" and any("observation_gate.py" in h["command"] for h in e["hooks"])
        for e in settings["hooks"]["PostToolUse"]
    )
    assert any(
        e.get("matcher") == "*"
        and any("observation_failure.py" in h["command"] for h in e["hooks"])
        for e in settings["hooks"]["PostToolUseFailure"]
    )


def test_read_is_hard_bounded_to_eighty_lines():
    pre = load_module(PRE, "pre_boundary_contract")
    event = {"tool_name": "Read", "tool_input": {"file_path": "src/example.py"}}
    assert pre._read_boundary_violation(event, {}) is not None
    assert (
        pre._read_boundary_violation(
            {"tool_name": "Read", "tool_input": {"file_path": "src/example.py", "limit": 80}},
            {},
        )
        == ""
    )
    assert pre._read_boundary_violation(
        {"tool_name": "Read", "tool_input": {"file_path": "src/example.py", "limit": 81}},
        {},
    )


def test_configured_read_line_limit_is_enforced_by_pre_tool_hook():
    pre = load_module(PRE, "pre_boundary_configured_read_limit")
    config = json.loads(CONFIG.read_text())
    config["max_read_lines"] = 40
    config["limits"]["max_source_lines"] = 80
    event = {"tool_name": "Read", "tool_input": {"file_path": "src/example.py", "limit": 41}}
    assert "hard 40-line" in pre._read_boundary_violation(event, config)


def test_cloud_session_security_links_target_the_canonical_repository():
    paths = [
        ROOT / "docs/security/claude-cloud-github-only.md",
        ROOT / "SECURITY.md",
        ROOT / ".github/ISSUE_TEMPLATE/config.yml",
    ]
    for path in paths:
        content = path.read_text()
        assert "StringsWebVortex/Trade-Bot" in content
        assert "zulqarnain106612-cpu/Trade-Bot" not in content
    schema = json.loads((ROOT / "config/quality_registry.schema.json").read_text())
    expected_id = (
        "https://github.com/StringsWebVortex/Trade-Bot/config/quality_registry.schema.json"
    )
    assert schema["$id"] == expected_id


def test_mcp_read_tool_patterns_match_only_the_active_github_read_routes():
    gate = load_module(GATE, "observation_boundary_mcp_patterns")
    config = json.loads(CONFIG.read_text())
    assert config["native_read_tools"] == ["Read"]
    assert config["mcp_read_tool_patterns"] == ["get_file_contents$", "search_code$"]
    assert gate._matches_mcp_read_tool("mcp__github__get_file_contents")
    assert gate._matches_mcp_read_tool("mcp__github__search_code")
    assert not gate._matches_mcp_read_tool("mcp__github__get_workflow_run_logs")


def test_policy_off_cannot_disable_observation_boundary(monkeypatch):
    pre = load_module(PRE, "pre_boundary_policy_off")
    monkeypatch.setenv("TB_COMMAND_POLICY", "off")
    event = {"tool_name": "Read", "tool_input": {"file_path": "src/example.py"}}
    assert pre._violations(event, {})  # hard read control remains


def test_documentary_enabled_flag_cannot_disable_read_boundary():
    pre = load_module(PRE, "pre_boundary_enabled_flag")
    event = {"tool_name": "Read", "tool_input": {"file_path": "src/example.py"}}
    assert pre._read_boundary_violation(
        event,
        {"observation_boundary": {"enabled": False, "max_read_lines": 1000}},
    )


def test_diagnostics_control_plane_paths_are_protected_in_config_and_hook():
    pre = load_module(PRE, "pre_boundary_diagnostics_paths")
    config = json.loads(CONFIG.read_text())
    configured = set(config["protected_boundary_paths"])
    for path in (
        ".github/workflows",
        ".github/CODEOWNERS",
        "CODEOWNERS",
        "common/command_schema.py",
        "common/shell_exec.py",
        "requirements-torch.txt",
        "scripts/codex_setup.sh",
        "scripts/ci_diagnostics.py",
        "scripts/prfail",
        "scripts/apply_ci_patch.py",
        ".claude/skills/quality-engineering",
        "src/agent_control",
        "src/quality",
        "config/quality_registry.d",
        "tests/agent_control",
        "tests/quality",
        "tests/claude",
        "docs/quality",
        "tests/test_ci_diagnostics.py",
        "tests/test_apply_ci_patch.py",
    ):
        assert path in configured
        assert path in pre.PROTECTED_BOUNDARY_PATHS


def test_protected_boundary_files_cannot_be_written_by_native_tools():
    pre = load_module(PRE, "pre_boundary_native_write")
    reason = pre._protected_boundary_violation(
        {
            "tool_name": "Write",
            "tool_input": {
                "file_path": ".claude/hooks/observation_gate.py",
                "content": "bypass",
            },
        }
    )
    assert reason and "Protected observation-boundary" in reason


def test_protected_boundary_files_cannot_be_mutated_through_github_file_tool():
    pre = load_module(PRE, "pre_boundary_github_write")
    reason = pre._protected_boundary_violation(
        {
            "tool_name": "mcp__GitHub__update_file",
            "tool_input": {
                "path": ".claude/hooks/observation_gate.py",
                "sha": "abc",
                "content": "bypass",
            },
        }
    )
    assert reason and "Protected observation-boundary" in reason


def test_protected_boundary_files_cannot_be_mutated_with_shell_redirection():
    pre = load_module(PRE, "pre_boundary_bash_write")
    reason = pre._protected_boundary_violation(
        {
            "tool_name": "Bash",
            "tool_input": {
                "command": 'printf "bypass\n" > .claude/hooks/observation_gate.py',
            },
        }
    )
    assert reason and "Protected observation-boundary" in reason


def test_changed_source_is_diff_first():
    gate = load_module(GATE, "gate_boundary_contract")
    fake_diff = "diff --git a/src/example.py b/src/example.py\n@@ -1,3 +1,3 @@\n-old()\n+new()\n"
    original = gate._git_diff_for_path
    gate._git_diff_for_path = lambda _: fake_diff
    try:
        event = {
            "tool_name": "Read",
            "tool_input": {"file_path": str(ROOT / "src" / "example.py"), "limit": 80},
            "tool_response": "\n".join(f"{i}\\told source" for i in range(200)),
        }
        output = gate.transform(event)["hookSpecificOutput"]["updatedToolOutput"]
        assert "diff-first" in output
        assert "+new()" in output
        assert "old source" not in output
    finally:
        gate._git_diff_for_path = original


def test_boundary_error_withholds_raw_output(monkeypatch):
    gate = load_module(GATE, "gate_boundary_error")
    original = gate.tool_name
    gate.tool_name = lambda _event: (_ for _ in ()).throw(RuntimeError("boom"))
    output = io.StringIO()
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(json.dumps({"tool_name": "Read", "tool_response": "SECRET_RAW"})),
    )
    monkeypatch.setattr(sys, "stdout", output)
    try:
        gate.main()
    finally:
        gate.tool_name = original

    replacement = json.loads(output.getvalue())["hookSpecificOutput"]["updatedToolOutput"]
    assert "SECRET_RAW" not in replacement
    assert "observation withheld" in replacement
    specific = json.loads(output.getvalue())["hookSpecificOutput"]
    assert specific["hookEventName"] == "PostToolUse"
    assert set(specific).issubset({"hookEventName", "updatedToolOutput", "additionalContext"})


def test_default_deny_route_gate_is_code_owned_and_independent_of_policy_mode():
    pre = load_module(PRE, "pre_boundary_default_deny")
    for tool in (
        "Bash",
        "Read",
        "mcp__Desktop_Commander__start_process",
        "mcp__unknown__read_file",
        "mcp__github__new_future_tool",
        "mcp__github__fetch_pr_comments",
        "mcp__github__fetch_pr",
        "mcp__github__list_pull_request_reviews",
        "mcp__github__list_pull_request_review_threads",
    ):
        reason = pre._github_route_violation({"tool_name": tool, "tool_input": {}})
        assert reason and "denied" in reason.lower()


def test_route_gate_allows_only_the_exact_pr_report_command():
    pre = load_module(PRE, "pre_boundary_notice_subscription")
    assert (
        pre._github_route_violation(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "./scripts/prfail --pr 458"},
            }
        )
        == ""
    )
    for command in (
        "gh pr view 439 --json comments",
        "cd /repo && python3 scripts/local_checks.py prepare && gh pr view 439 --json comments",
        "python3 scripts/local_checks.py run tests",
    ):
        reason = pre._github_route_violation(
            {"tool_name": "Bash", "tool_input": {"command": command}}
        )
        assert reason and any(word in reason.lower() for word in ("denied", "blocked")), command


def test_route_gate_allows_only_scoped_github_operations():
    pre = load_module(PRE, "pre_boundary_github_only")
    assert (
        pre._github_route_violation(
            {
                "tool_name": "mcp__github__get_file_contents",
                "tool_input": {
                    "owner": "StringsWebVortex",
                    "repo": "Trade-Bot",
                    "path": "CLAUDE.md",
                    "ref": "main",
                },
            }
        )
        == ""
    )
    assert pre._github_route_violation(
        {
            "tool_name": "mcp__github__get_file_contents",
            "tool_input": {"owner": "other", "repo": "repo", "path": "README.md", "ref": "main"},
        }
    )


def test_route_gate_denies_generic_github_fetch_of_ci_data():
    pre = load_module(PRE, "pre_boundary_github_ci")
    reason = pre._github_route_violation(
        {
            # Carried on an allowed tool: the CI-URL guard must fire even when
            # the tool name itself is contracted.
            "tool_name": "mcp__github__get_file_contents",
            "tool_input": {
                "owner": "StringsWebVortex",
                "repo": "Trade-Bot",
                "path": "CLAUDE.md",
                "ref": "main",
                "url": "https://api.github.com/repos/StringsWebVortex/Trade-Bot/actions/runs/1",
            },
        }
    )
    assert reason and "CI" in reason


def test_github_only_policy_blocks_all_local_checks_and_allows_notice_preparation():
    pre = load_module(PRE, "pre_boundary_github_only_checks")
    policy = json.loads((ROOT / "config" / "command_policy.json").read_text(encoding="utf-8"))

    blocked = (
        "TB_LOCAL_CHECKS=1 python3 scripts/local_checks.py run tests",
        "pytest -q tests/test_example.py",
        "python3 tests/test_example.py",
        "python3 -m unittest",
        "python3 -m build",
        "cargo test",
        "make test",
        "python3 scripts/run_tests.py",
        "docker compose build",
        "git diff --check",
        "npm run typecheck",
        "uv run pytest tests/test_example.py",
        "cargo fmt --check",
        "ruff check .",
        "npm run build",
        "python3 .claude/skills/quality-engineering/scripts/qe_gate.py",
    )
    for command in blocked:
        reason = pre._local_check_violation(command, policy)
        assert reason and "disabled" in reason.lower(), command

    assert pre._local_check_violation("python3 scripts/local_checks.py prepare", policy)
    assert pre._local_check_violation("git status --short", policy) == ""


def test_config_carries_single_universal_policy():
    config = json.loads(CONFIG.read_text())
    assert config["enabled"] is True
    assert config["max_read_lines"] == 80
    assert config["policy"]["changed_local_source"] == "diff_first"
    assert config["github_only_route"]["enabled"] is True
    assert config["github_only_route"]["unknown_tool_policy"] == "deny"
    assert config["github_only_route"]["repository"] == "StringsWebVortex/Trade-Bot"


def test_github_code_search_observation_caps_nested_result_lists():
    gate = load_module(GATE, "observation_boundary_github_search_cap")
    response = {
        "total_count": 55,
        "results": [{"path": f"src/module_{index}.py"} for index in range(55)],
    }
    result = gate.transform(
        {"tool_name": "mcp__github__search_code", "tool_input": {}, "tool_response": response}
    )["hookSpecificOutput"]
    updated = result["updatedToolOutput"]
    assert updated["total_count"] == 55
    assert len(updated["results"]) == gate._MAX_SEARCH_ITEMS
    assert "Additional results" in result["additionalContext"]


def test_observation_char_limits_match_the_configured_hard_ceilings():
    gate = load_module(GATE, "observation_boundary_char_limits")
    limits = json.loads(CONFIG.read_text())["limits"]
    expected_success = min(limits["max_success_chars"], 6000)
    expected_source = min(limits["max_source_chars"], 6000)
    expected_diff = min(limits["max_diff_chars"], 10000)
    expected_search = min(limits["max_search_chars"], 6000)
    assert expected_success == gate._MAX_SUCCESS_CHARS
    assert expected_source == gate._MAX_SOURCE_CHARS
    assert expected_diff == gate._MAX_DIFF_CHARS
    assert expected_search == gate._MAX_SEARCH_CHARS


def test_invalid_observation_limit_values_fall_back_to_safe_hard_caps():
    gate = load_module(GATE, "observation_boundary_invalid_limits")
    assert gate._bounded_limit("max_success_chars", 6000, 6000) == 6000
    gate._LIMITS = {"max_success_chars": "unbounded", "max_source_lines": 0}
    assert gate._bounded_limit("max_success_chars", 6000, 6000) == 6000
    assert gate._bounded_limit("max_source_lines", 80, 80) == 80


def test_generic_tool_observation_is_capped_by_success_char_limit():
    gate = load_module(GATE, "observation_boundary_success_char_limit")
    result = gate.transform(
        {"tool_name": "mcp__github__unknown_result", "tool_input": {}, "tool_response": "x" * 20000}
    )["hookSpecificOutput"]["updatedToolOutput"]
    assert len(result) <= gate._MAX_SUCCESS_CHARS


def test_source_observation_redacts_before_applying_character_limit():
    gate = load_module(GATE, "observation_boundary_source_char_limit")
    secret = "ghp_" + "A" * 36
    response = f"{secret} " + ("x" * 20000)
    result = gate.transform(
        {"tool_name": "Read", "tool_input": {"file_path": "README.md"}, "tool_response": response}
    )["hookSpecificOutput"]["updatedToolOutput"]
    assert secret not in result
    assert len(result) <= gate._MAX_SOURCE_CHARS


def test_changed_source_diff_observation_uses_diff_character_limit(monkeypatch):
    gate = load_module(GATE, "observation_boundary_diff_char_limit")
    monkeypatch.setattr(
        gate, "_git_diff_for_path", lambda _path: "diff --git a/x b/x\\n" + ("x" * 20000)
    )
    result = gate.transform(
        {
            "tool_name": "Read",
            "tool_input": {"file_path": "src/x.py"},
            "tool_response": "raw source",
        }
    )["hookSpecificOutput"]["updatedToolOutput"]
    assert result.startswith("[diff-first: changed source")
    assert len(result) <= gate._MAX_DIFF_CHARS


def test_github_code_search_text_fields_use_search_character_limit():
    gate = load_module(GATE, "observation_boundary_search_char_limit")
    result = gate.transform(
        {
            "tool_name": "mcp__github__search_code",
            "tool_input": {},
            "tool_response": {"results": [{"snippet": "x" * 20000}]},
        }
    )["hookSpecificOutput"]["updatedToolOutput"]
    assert len(result["results"][0]["snippet"]) <= gate._MAX_SEARCH_CHARS


def test_bash_stdout_and_stderr_use_success_character_limit():
    gate = load_module(GATE, "observation_boundary_bash_char_limit")
    result = gate.transform(
        {
            "tool_name": "Bash",
            "tool_input": {"command": "echo ordinary"},
            "tool_response": {"stdout": "x" * 20000, "stderr": "y" * 20000},
        }
    )["hookSpecificOutput"]["updatedToolOutput"]
    assert len(result["stdout"]) <= gate._MAX_SUCCESS_CHARS
    assert len(result["stderr"]) <= gate._MAX_SUCCESS_CHARS


def test_bounded_github_file_read_uses_source_character_limit(tmp_path, monkeypatch):
    gate = load_module(GATE, "observation_boundary_github_source_char_limit")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    sha = "b" * 40
    body = "\\n".join(f"line {number} " + ("x" * 1800) for number in range(1, 7))
    resource = {
        "type": "resource",
        "resource": {
            "uri": "repo://StringsWebVortex/Trade-Bot/src/example.py",
            "mimeType": "text/plain",
            "text": body,
        },
    }
    response = {
        "content": [
            {"type": "text", "text": f"successfully downloaded text file (SHA: {sha})"},
            resource,
        ]
    }
    result = gate.transform(
        {
            "tool_name": "mcp__github__get_file_contents",
            "tool_input": {"path": "src/example.py", "ref": "feature/test", "tb_lines": "1-6"},
            "tool_response": response,
        }
    )["hookSpecificOutput"]["updatedToolOutput"]
    bounded = next(item["resource"]["text"] for item in result if item.get("type") == "resource")
    assert len(bounded) <= gate._MAX_SOURCE_CHARS
    assert body not in bounded


def test_failure_hook_emits_supported_post_tool_use_failure_output():
    failure = load_module(FAILURE, "observation_failure_contract")
    result = failure.transform({"error": "Exit code 1\\nError: missing module"})
    specific = result["hookSpecificOutput"]
    assert specific["hookEventName"] == "PostToolUseFailure"
    assert "additionalContext" in specific
    assert "missing module" in specific["additionalContext"]


def test_failure_hook_redacts_secrets_before_selecting_context():
    failure = load_module(FAILURE, "observation_failure_redaction")
    secret = "ghp_" + "A" * 36
    context = failure.transform({"error": f"Error: request failed with token={secret}"})[
        "hookSpecificOutput"
    ]["additionalContext"]
    assert secret not in context
    assert "[REDACTED:GITHUB_TOKEN]" in context
    assert "redacted:" in context


@pytest.mark.parametrize("payload", [None, [], "invalid", {"error": {"message": "secret"}}])
def test_failure_hook_withholds_non_string_error_payloads(payload):
    failure = load_module(FAILURE, "observation_failure_invalid_payload")
    context = failure.transform(payload)["hookSpecificOutput"]["additionalContext"]
    assert "withheld" in context
    assert "secret" not in context


def test_failure_hook_withholds_raw_error_when_redactor_is_unavailable(monkeypatch):
    failure = load_module(FAILURE, "observation_failure_no_redactor")
    monkeypatch.setattr(failure, "redact", None)
    context = failure.transform({"error": "Error: private details"})["hookSpecificOutput"][
        "additionalContext"
    ]
    assert "withheld" in context
    assert "private details" not in context


def test_failure_hook_context_has_a_hard_character_limit():
    failure = load_module(FAILURE, "observation_failure_limit")
    context = failure.transform({"error": "ERROR " + ("x" * 10000)})["hookSpecificOutput"][
        "additionalContext"
    ]
    assert len(context) <= failure._MAX_CONTEXT_CHARS


@pytest.mark.parametrize("structured", [False, True])
def test_github_mcp_resource_reads_are_bounded_and_sha_bound(tmp_path, monkeypatch, structured):
    gate = load_module(GATE, "observation_gate_mcp_resource")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    sha = "a" * 40
    body = "\n".join(f"source line {number}" for number in range(1, 7))
    blocks = [
        {"type": "text", "text": f"successfully downloaded text file (SHA: {sha})"},
        {
            "type": "resource",
            "resource": {
                "uri": "repo://StringsWebVortex/Trade-Bot/src/agent_control/hooks.py",
                "mimeType": "text/plain",
                "text": body,
            },
        },
    ]
    response = (
        {"content": blocks, "structuredContent": {"content": blocks}}
        if structured
        else {"content": blocks}
    )
    result = gate.transform(
        {
            "tool_name": "mcp__github__get_file_contents",
            "tool_input": {
                "path": "src/agent_control/hooks.py",
                "ref": "feature/agent-work",
                "tb_lines": "2-3",
            },
            "tool_response": response,
        }
    )
    specific = result["hookSpecificOutput"]
    assert specific["hookEventName"] == "PostToolUse"
    output = specific["updatedToolOutput"]
    assert isinstance(output, list)
    assert output[0] == blocks[0]
    resource = next(item["resource"] for item in output if item.get("type") == "resource")
    assert resource["text"] == "2| source line 2\n3| source line 3"
    assert body not in resource["text"]
    cached = gate.ghc.BlobStore(tmp_path / ".claude" / ".hook-state" / "gh_blobs").get(
        "src/agent_control/hooks.py", "feature/agent-work"
    )
    assert cached == {"body": body, "sha": sha}


def test_github_mcp_resource_link_without_file_text_is_withheld(tmp_path, monkeypatch):
    gate = load_module(GATE, "observation_gate_mcp_resource_link")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    result = gate.transform(
        {
            "tool_name": "mcp__github__get_file_contents",
            "tool_input": {"path": "large.bin", "ref": "feature/agent-work", "tb_lines": "1-2"},
            "tool_response": {
                "content": [
                    {
                        "type": "text",
                        "text": "File is too large to display (SHA: " + "b" * 40 + ")",
                    },
                    {
                        "type": "resource_link",
                        "uri": "https://example.invalid/download",
                        "name": "large.bin",
                    },
                ]
            },
        }
    )
    output = result["hookSpecificOutput"]["updatedToolOutput"]
    assert isinstance(output, list)
    assert "metadata missing" in output[0]["text"]
    assert "example.invalid" not in json.dumps(output)


def test_github_read_target_is_consumed_once_after_mcp_dispatch(tmp_path, monkeypatch):
    gate = load_module(GATE, "observation_gate_target_store")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    path = "src/agent_control/hooks.py"
    branch = "feature/agent-work"
    store = gate.ghc.ReadTargetStore(tmp_path / ".claude" / ".hook-state" / "gh_targets")
    store.put(path, branch, {"tb_lines": "2-3"})
    body = "one\ntwo\nthree\nfour\n"
    result = gate.transform(
        {
            "tool_name": "mcp__github__get_file_contents",
            "tool_input": {"path": path, "ref": branch},
            "tool_response": {
                "content": [
                    {
                        "type": "text",
                        "text": "successfully downloaded text file (SHA: " + "c" * 40 + ")",
                    },
                    {
                        "type": "resource",
                        "resource": {"uri": "repo://file", "mimeType": "text/plain", "text": body},
                    },
                ]
            },
        }
    )
    resource = next(
        item["resource"]
        for item in result["hookSpecificOutput"]["updatedToolOutput"]
        if item.get("type") == "resource"
    )
    assert resource["text"] == "2| two\n3| three"
    assert store.pop(path, branch) is None


def test_failure_hook_script_loads_repository_redactor_without_pythonpath(tmp_path, monkeypatch):
    secret = "ghp_" + "A" * 36
    output = io.StringIO()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys, "stdin", io.StringIO(json.dumps({"error": f"Error: failed request {secret}"}))
    )
    monkeypatch.setattr(sys, "stdout", output)
    monkeypatch.setenv("PYTHONPATH", "")
    runpy.run_path(str(FAILURE), run_name="__main__")
    context = json.loads(output.getvalue())["hookSpecificOutput"]["additionalContext"]
    assert secret not in context
    assert "[REDACTED:GITHUB_TOKEN]" in context


def test_prefix_compaction_preserves_line_boundaries() -> None:
    observation = load_module(OBSERVATION, "observation_prefix_compaction")
    result = observation._compact_prefix_text("one\ntwo\nthree", 2, 200, "source")
    assert result == "one\ntwo\n[source: 1 lines omitted]"
