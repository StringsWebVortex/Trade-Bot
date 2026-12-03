"""Contract tests for the Claude scaffold validator."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.claude.validate_scaffold import (
    REQUIRED_AGENT_FILES,
    REQUIRED_FILES,
    ScaffoldValidator,
    find_root,
)


def write(root: Path, relative: str, content: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def valid_tree(root: Path) -> None:
    for relative in REQUIRED_FILES:
        write(root, relative, "# fixture\n")
    write(
        root,
        "config/command_policy.schema.json",
        json.dumps({"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object"}),
    )
    write(
        root,
        "config/observation_boundary.schema.json",
        json.dumps({"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object"}),
    )
    write(
        root,
        "config/command_policy.json",
        json.dumps(
            {
                "policy_version": "1.0",
                "enforcement": "block",
                "local_checks": {"enabled": False, "github_only": True},
                "github_route": {"repository": "StringsWebVortex/Trade-Bot"},
                "ci_log_access": {
                    "allowed_patterns": [r"^\s*\./scripts/prfail\s+--pr\s+[1-9][0-9]*\s*$"]
                },
            }
        ),
    )
    write(
        root,
        "config/observation_boundary.json",
        json.dumps(
            {
                "version": 1,
                "enabled": True,
                "max_read_lines": 80,
                "limits": {"max_source_lines": 80},
                "mcp_read_tool_patterns": ["get_file_contents$"],
                "protected_boundary_paths": [
                    "CODEOWNERS",
                    ".claude/settings.json",
                    "config/command_policy.json",
                    "config/observation_boundary.json",
                    "requirements-torch.txt",
                    "scripts/codex_setup.sh",
                    ".github/workflows",
                    "src/agent_control",
                    "src/quality",
                    ".claude/skills/quality-engineering",
                    "config/quality_registry.d",
                    "tests/agent_control",
                    "tests/quality",
                    "tests/claude",
                    "docs/quality",
                ],
                "github_only_route": {"repository": "StringsWebVortex/Trade-Bot"},
            }
        ),
    )
    write(
        root,
        ".claude/settings.json",
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/pre_tool_use.py',
                                }
                            ],
                        }
                    ],
                    "PostToolUse": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/observation_gate.py',
                                },
                                {
                                    "type": "command",
                                    "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/task_lifecycle.py post-bash',
                                },
                            ],
                        },
                        {
                            "matcher": "mcp__github__create_or_update_file",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/quality_gate.py',
                                }
                            ],
                        },
                    ],
                    "PostToolUseFailure": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/observation_failure.py',
                                }
                            ],
                        }
                    ],
                    "Stop": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/completion_gate.py',
                                }
                            ],
                        }
                    ],
                    "PreCompact": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/precompact_checkpoint.py',
                                }
                            ],
                        }
                    ],
                    "SessionStart": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/task_lifecycle.py session-start',
                                }
                            ],
                        }
                    ],
                },
                "permissions": {
                    "allow": [
                        "Bash(./scripts/prfail --pr *)",
                        "mcp__github__get_file_contents",
                        "mcp__github__create_or_update_file",
                        "mcp__github__pull_request_read",
                        "mcp__github__search_code",
                        "mcp__github__create_branch",
                        "mcp__github__create_pull_request",
                    ],
                    "deny": [
                        "Read",
                        "Write",
                        "Edit",
                        "Glob",
                        "Grep",
                        "LS",
                        "WebFetch",
                        "WebSearch",
                        "MultiEdit",
                        "NotebookRead",
                        "NotebookEdit",
                        "PowerShell",
                        "Monitor",
                        "CronCreate",
                        "RemoteTrigger",
                        "ScheduleWakeup",
                        "mcp__github__subscribe_pr_activity",
                    ],
                },
            }
        ),
    )
    read_only = {
        "async-security-reviewer",
        "auditor",
        "context-gatherer",
        "explorer",
        "reviewer",
        "test-runner",
    }
    read_tools = (
        "mcp__github__get_file_contents, mcp__github__search_code, mcp__github__pull_request_read"
    )
    write_tools = (
        "Bash, mcp__github__get_file_contents, mcp__github__search_code, "
        "mcp__github__pull_request_read, mcp__github__create_or_update_file, "
        "mcp__github__create_branch, mcp__github__create_pull_request"
    )
    for filename in REQUIRED_AGENT_FILES:
        name = filename.removesuffix(".md")
        tools = read_tools if name in read_only else write_tools
        description = (
            "Read-only GitHub research agent"
            if name in read_only
            else "GitHub feature-branch implementation agent"
        )
        body = (
            "Review repository evidence."
            if name in read_only
            else "Use ./scripts/prfail --pr <PR_NUMBER> only for bounded CI diagnostics."
        )
        write(
            root,
            f".claude/agents/{filename}",
            "\n".join(
                [
                    "---",
                    f"name: {name}",
                    f"description: {description}",
                    f"tools: {tools}",
                    "model: sonnet",
                    "---",
                    body,
                    "",
                ]
            ),
        )
    write(
        root,
        "src/agent_control/hook_protocol.py",
        'EVENTS = ("stop", "precompact", "session-start", "post-bash")\n',
    )
    write(
        root,
        ".claude/skills/quality-engineering/SKILL.md",
        "---\nname: quality-engineering\ndescription: Run quality gates\n---\nQE skill.\n",
    )
    write(
        root,
        ".claude/skills/quality-engineering/schemas/qe_config.schema.json",
        json.dumps(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "type": "object",
                "required": ["version"],
            }
        ),
    )
    write(
        root,
        ".claude/skills/quality-engineering/schemas/change_plan.schema.json",
        json.dumps({"$schema": "http://json-schema.org/draft-07/schema#", "type": "object"}),
    )
    write(
        root,
        ".claude/skills/quality-engineering/qe.config.json",
        json.dumps(
            {
                "version": "1",
                "name": "quality-engineering",
                "gates": [
                    {
                        "id": "unit",
                        "why": "Run the unit tests before completing the change.",
                        "command": "python -m pytest",
                        "blocking": True,
                    }
                ],
                "never": [],
                "registry": {
                    "path": "config/quality_registry.json",
                    "schema": "config/quality_registry.schema.json",
                    "loader": "src/quality/registry.py",
                    "generated_docs": [
                        {
                            "generator": "scripts/generate_quality_docs.py",
                            "doc": "docs/quality/REQUIREMENTS_TRACEABILITY.md",
                        }
                    ],
                    "id_prefixes": {"REG-": "regression"},
                },
            }
        ),
    )


def test_valid_scaffold_passes(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    assert ScaffoldValidator(tmp_path).validate() == []


def test_missing_required_file_is_reported(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    (tmp_path / "CLAUDE.md").unlink()
    assert any(
        "CLAUDE.md" in item and "missing" in item for item in ScaffoldValidator(tmp_path).validate()
    )


def test_missing_required_agent_role_is_reported(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    (tmp_path / ".claude/agents/test-runner.md").unlink()
    errors = ScaffoldValidator(tmp_path).validate()
    assert any("test-runner.md" in item and "required agent role" in item for item in errors)


def test_missing_qe_registry_reference_script_is_reported(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    (tmp_path / ".claude/skills/quality-engineering/scripts/qe_registry_refs.py").unlink()
    errors = ScaffoldValidator(tmp_path).validate()
    assert any(
        "qe_registry_refs.py" in item and "required scaffold file" in item for item in errors
    )


def test_missing_hook_target_is_reported(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    (tmp_path / ".claude/hooks/post_edit_check.sh").unlink()
    errors = ScaffoldValidator(tmp_path).validate()
    assert any("post_edit_check.sh" in item and "missing" in item for item in errors)


def test_invalid_settings_json_is_reported(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    write(tmp_path, ".claude/settings.json", "{")
    assert any("invalid JSON" in item for item in ScaffoldValidator(tmp_path).validate())


def test_hook_without_repo_hook_reference_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    settings = json.loads((tmp_path / ".claude/settings.json").read_text())
    settings["hooks"]["PostToolUse"][0]["hooks"][0]["command"] = "echo unsafe"
    write(tmp_path, ".claude/settings.json", json.dumps(settings))
    assert any("must reference" in item for item in ScaffoldValidator(tmp_path).validate())


def test_agent_frontmatter_fields_are_required(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    write(tmp_path, ".claude/agents/bad.md", "---\nname: bad\n---\n")
    errors = ScaffoldValidator(tmp_path).validate()
    assert any("description" in item and "required" in item for item in errors)


def test_duplicate_agent_names_are_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    write(
        tmp_path,
        ".claude/agents/duplicate.md",
        "---\nname: reviewer\ndescription: Duplicate\ntools: Read\nmodel: haiku\n---\n",
    )
    assert any("duplicate agent name" in item for item in ScaffoldValidator(tmp_path).validate())


def test_duplicate_gate_ids_are_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    config_path = tmp_path / ".claude/skills/quality-engineering/qe.config.json"
    config = json.loads(config_path.read_text())
    config["gates"].append(dict(config["gates"][0]))
    write(tmp_path, ".claude/skills/quality-engineering/qe.config.json", json.dumps(config))
    assert any("duplicate gate id" in item for item in ScaffoldValidator(tmp_path).validate())


def test_registry_path_traversal_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    config_path = tmp_path / ".claude/skills/quality-engineering/qe.config.json"
    config = json.loads(config_path.read_text())
    config["registry"]["loader"] = "../outside.py"
    write(tmp_path, ".claude/skills/quality-engineering/qe.config.json", json.dumps(config))
    assert any("escapes repository root" in item for item in ScaffoldValidator(tmp_path).validate())


def test_missing_generated_document_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    config_path = tmp_path / ".claude/skills/quality-engineering/qe.config.json"
    config = json.loads(config_path.read_text())
    config["registry"]["generated_docs"][0]["doc"] = "docs/missing.md"
    write(tmp_path, ".claude/skills/quality-engineering/qe.config.json", json.dumps(config))
    assert any("docs/missing.md" in item for item in ScaffoldValidator(tmp_path).validate())


def test_root_detection_uses_repository_markers(tmp_path: Path) -> None:
    write(tmp_path, "CLAUDE.md", "")
    write(tmp_path, ".claude/settings.json", "{}")
    write(tmp_path, "pyproject.toml", "")
    nested = tmp_path / "scripts" / "claude"
    nested.mkdir(parents=True)
    assert find_root(nested) == tmp_path


def test_validator_deduplicates_and_sorts_errors(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    (tmp_path / ".claude/agents/reviewer.md").write_text("not frontmatter", encoding="utf-8")
    errors = ScaffoldValidator(tmp_path).validate()
    assert errors == sorted(set(errors))


def test_validator_rejects_local_patch_bash_permission(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    settings = json.loads((tmp_path / ".claude/settings.json").read_text())
    settings["permissions"]["allow"].append("Bash(python3 scripts/apply_ci_patch.py *)")
    write(tmp_path, ".claude/settings.json", json.dumps(settings))
    errors = ScaffoldValidator(tmp_path).validate()
    assert any("only the exact prfail CI diagnostic command" in item for item in errors)


def test_bash_agent_cannot_recommend_local_patch_execution(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    write(
        tmp_path,
        ".claude/agents/fixer.md",
        "---\nname: fixer\ndescription: Fix code\ntools: Bash, mcp__github__create_or_update_file, mcp__github__create_branch\nmodel: sonnet\n---\nUse scripts/apply_ci_patch.py to write files.\n",
    )
    errors = ScaffoldValidator(tmp_path).validate()
    assert any("apply_ci_patch.py" in item for item in errors)


def test_validator_rejects_native_edit_quality_matcher(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    settings = json.loads((tmp_path / ".claude/settings.json").read_text())
    settings["hooks"]["PostToolUse"][1]["matcher"] = "Write|mcp__github__create_or_update_file"
    write(tmp_path, ".claude/settings.json", json.dumps(settings))
    errors = ScaffoldValidator(tmp_path).validate()
    assert any("native edit hooks are not part" in item for item in errors)
