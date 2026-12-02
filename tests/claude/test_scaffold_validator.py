"""Contract tests for the Claude scaffold validator."""
from __future__ import annotations

import json
from pathlib import Path

from scripts.claude.validate_scaffold import ScaffoldValidator, find_root


def write(root: Path, relative: str, content: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def valid_tree(root: Path) -> None:
    files = (
        "CLAUDE.md",
        "CODEOWNERS",
        ".github/CODEOWNERS",
        "audit/codebase_index.md",
        "scripts/index.sh",
        "tests/test_codebase_index.py",
        ".claude/hooks/pre_tool_use.py",
        ".claude/hooks/_gh_contract.py",
        ".claude/hooks/observation_gate.py",
        ".claude/hooks/observation_failure.py",
        ".claude/hooks/precompact_checkpoint.py",
        ".claude/hooks/completion_gate.py",
        ".claude/hooks/task_lifecycle.py",
        ".claude/hooks/post_edit_check.py",
        ".claude/hooks/post_edit_check.sh",
        ".claude/hooks/quality_gate.py",
        ".claude/skills/quality-engineering/scripts/qe_gate.py",
        ".claude/skills/quality-engineering/scripts/qe_new_requirement.py",
        ".claude/skills/quality-engineering/schemas/change_plan.schema.json",
        "config/quality_registry.json",
        "config/quality_registry.schema.json",
        "config/observation_boundary.json",
        "config/command_policy.json",
        "common/command_schema.py",
        "tests/test_pre_tool_use_hook.py",
        "tests/test_github_route_contract.py",
        "scripts/claude/__init__.py",
        "scripts/claude/validate_scaffold.py",
        "tests/claude/__init__.py",
        "tests/claude/test_scaffold_validator.py",
        "tests/claude/test_quality_gate_hook.py",
        "tests/claude/test_observation_failure_hook.py",
        "tests/claude/test_observation_write_evidence.py",
        "tests/claude/test_post_edit_check_hook.py",
        "docs/claude-scaffold/SCAFFOLD_CONTRACT.md",
        "src/quality/registry.py",
        "scripts/generate_quality_docs.py",
        "docs/quality/REQUIREMENTS_TRACEABILITY.md",
        ".github/workflows/ci.yml",
    )
    for relative in files:
        write(root, relative, "# fixture\n")
    write(
        root,
        ".github/workflows/ci.yml",
        "\n".join(
            (
                "merge_group:",
                "pull_request:",
                "python-lint:",
                "python-tests:",
                "python-coverage-floors:",
                "architecture:",
                "frontend:",
                "CI gate (all jobs green)",
                "ruff check .",
                "coverage report -m",
                "npm test",
                "npm run test:browser",
                "npm run build",
                "qe_gate.py --json",
            )
        ),
    )

    owner_policy = """# fixture owner policy
/.claude/ @owner
/CLAUDE.md @owner
/.github/CODEOWNERS @owner
/.github/workflows/ @owner
/.githooks/ @owner
/config/command_policy.json @owner
/config/observation_boundary.json @owner
/config/quality_registry.d/ @owner
/src/agent_control/ @owner
/tests/claude/ @owner
/scripts/claude/ @owner
/scripts/prfail @owner
/scripts/ci_diagnostics.py @owner
/scripts/apply_ci_patch.py @owner
"""
    write(root, "CODEOWNERS", owner_policy)
    write(root, ".github/CODEOWNERS", owner_policy)

    write(
        root,
        ".claude/hooks/_gh_contract.py",
        """CONTRACTS: dict[str, str] = {
    "get_file_contents": "scoped read",
    "search_code": "scoped search",
    "pull_request_read": "PR metadata read",
    "create_or_update_file": "SHA-bound write",
}
DENIED_TOOLS: dict[str, str] = {
    "delete_file": "destructive",
}
VERIFIED_SERVER_TOOLS: frozenset[str] = frozenset({
    "get_file_contents",
    "search_code",
    "pull_request_read",
    "create_or_update_file",
    "delete_file",
})
""",
    )
    write(
        root,
        ".claude/hooks/pre_tool_use.py",
        "def _read_boundary_violation(): pass\n"
        "def _protected_boundary_violation(): pass\n"
        "def _github_route_violation(): pass\n"
        "def _local_check_violation(): pass\n",
    )
    write(
        root,
        ".claude/hooks/observation_gate.py",
        'def _git_diff_for_path(): pass\n"diff-first"\n"observation withheld"\n',
    )
    write(
        root,
        ".claude/settings.json",
        json.dumps(
            {
                "permissions": {
                    "allow": [
                        "mcp__github__get_file_contents",
                        "mcp__github__search_code",
                        "mcp__github__pull_request_read",
                        "mcp__github__create_or_update_file",
                        "Task",
                        "Bash(./scripts/prfail --pr *)",
                        "Bash(python3 scripts/apply_ci_patch.py *)",
                    ],
                    "deny": [
                        "Read", "Write", "Edit", "Glob", "Grep", "LS", "WebFetch", "WebSearch",
                        "mcp__remote-devices__*", "mcp__Desktop_Commander__*", "mcp__vscode-debug__*",
                        "ScheduleWakeup", "CronCreate", "RemoteTrigger", "mcp__github__subscribe_pr_activity",
                    ],
                },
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
                            "matcher": "Bash",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/task_lifecycle.py post-bash',
                                }
                            ],
                        },
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/observation_gate.py',
                                },
                            ],
                        },
                        {
                            "matcher": "mcp__github__create_or_update_file",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": '"$CLAUDE_PROJECT_DIR"/.claude/hooks/post_edit_check.sh',
                                }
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
                        }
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
                    "Stop": [
                        {
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": 'python3 "$CLAUDE_PROJECT_DIR"/.claude/hooks/completion_gate.py',
                                }
                            ],
                        }
                    ],
                },
                "permissions": {
                    "allow": [
                        "mcp__github__get_file_contents",
                        "mcp__github__search_code",
                        "mcp__github__pull_request_read",
                        "mcp__github__create_or_update_file",
                        "Task",
                        "Bash(./scripts/prfail --pr *)",
                        "Bash(python3 scripts/apply_ci_patch.py *)",
                    ],
                    "deny": [
                        "Read", "Write", "Edit", "Glob", "Grep", "LS", "WebFetch", "WebSearch",
                        "mcp__remote-devices__*", "mcp__Desktop_Commander__*", "mcp__vscode-debug__*",
                        "ScheduleWakeup", "CronCreate", "RemoteTrigger", "mcp__github__subscribe_pr_activity",
                    ],
                },
            }
        ),
    )
    agent_tools = {
        "async-security-reviewer": "mcp__github__get_file_contents, mcp__github__search_code",
        "auditor": "mcp__github__get_file_contents, mcp__github__search_code, mcp__github__pull_request_read",
        "context-gatherer": "mcp__github__get_file_contents, mcp__github__search_code",
        "debugger": "mcp__github__get_file_contents, mcp__github__search_code, mcp__github__create_or_update_file, Bash",
        "editor": "mcp__github__get_file_contents, mcp__github__search_code, mcp__github__create_or_update_file",
        "explorer": "mcp__github__get_file_contents, mcp__github__search_code",
        "fixer": "mcp__github__get_file_contents, mcp__github__search_code, mcp__github__create_or_update_file, Bash",
        "reviewer": "mcp__github__get_file_contents, mcp__github__search_code, mcp__github__pull_request_read",
        "test-runner": "mcp__github__get_file_contents, mcp__github__search_code, Bash",
    }
    for name, tools in agent_tools.items():
        write(
            root,
            f".claude/agents/{name}.md",
            f"""---
name: {name}
description: Test agent
tools: {tools}
model: sonnet
---
Review.
""",
        )
    write(
        root,
        ".claude/skills/quality-engineering/scripts/qe_gate.py",
        '@_register("gate-scaffold-contract")\ndef gate_scaffold_contract(): pass\n'
        '@_register("gate-registry-evidence")\ndef gate_registry_evidence(): pass\n',
    )
    write(
        root,
        ".github/workflows/ci.yml",
        "merge_group:\npull_request:\npython-lint:\npython-tests:\npython-coverage-floors:\narchitecture:\nfrontend:\nCI gate (all jobs green)\nruff check .\ncoverage report -m\nnpm test\nnpm run test:browser\nnpm run build\nqe_gate.py --json\n",
    )
    write(
        root,
        "audit/codebase_index.md",
        "## Agent Scaffold and Control Plane\nStringsWebVortex/Trade-Bot\n.claude/settings.json\n.claude/hooks/pre_tool_use.py\nscripts/claude/validate_scaffold.py\ntests/claude/\n",
    )
    write(root, "scripts/index.sh", "## Agent Scaffold and Control Plane\n")
    write(
        root,
        "config/command_policy.json",
        json.dumps({
            "local_checks": {"enabled": False},
            "ci_log_access": {
                "enabled": True,
                "denied_tool_patterns": [
                    "mcp__*__*job*log*",
                    "mcp__*__*workflow*log*",
                    "mcp__*__*workflow*artifact*",
                    "mcp__*__*check*run*",
                ],
            },
        }),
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
        ".claude/skills/quality-engineering/qe.config.json",
        json.dumps(
            {
                "version": "1",
                "name": "quality-engineering",
                "gates": [
                    {
                        "id": "gate-scaffold-contract",
                        "why": "Validate the active agent scaffold and hook contracts.",
                        "command": ".claude/skills/quality-engineering/scripts/qe_gate.py --only gate-scaffold-contract",
                        "blocking": True,
                    },
                    {
                        "id": "gate-registry-evidence",
                        "why": "Validate requirement registry evidence and references.",
                        "command": ".claude/skills/quality-engineering/scripts/qe_gate.py --only gate-registry-evidence",
                        "blocking": True,
                    },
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
    write(
        root,
        "config/observation_boundary.json",
        json.dumps(
            {
                "enabled": True,
                "max_read_lines": 80,
                "allowed_branch_bases": ["main", "claude/project-thread-96rsrm", "codex/agent-scaffold-e2e-hardening", "codex/agent-scaffold-verified-repair"],
                "allowed_pull_request_bases": ["main", "claude/project-thread-96rsrm", "codex/agent-scaffold-e2e-hardening"],
                "github_only_route": {
                    "enabled": True,
                    "unknown_tool_policy": "deny",
                    "repository": "StringsWebVortex/Trade-Bot",
                },
                "protected_boundary_paths": [
                    ".github/workflows", ".github/CODEOWNERS", "common/command_schema.py",
                    "common/shell_exec.py", "scripts/ci_diagnostics.py", "scripts/prfail",
                    "scripts/apply_ci_patch.py", "tests/test_ci_diagnostics.py",
                    "tests/test_apply_ci_patch.py",
                    "tests/test_arch_ignore_scoping.py", "scripts/claude/__init__.py", "scripts/claude/validate_scaffold.py",
                    "tests/claude/__init__.py", "tests/claude/test_scaffold_validator.py", "tests/claude/test_quality_gate_hook.py", "tests/claude/test_observation_failure_hook.py", "tests/claude/test_observation_write_evidence.py", "tests/claude/test_post_edit_check_hook.py",
                    "docs/claude-scaffold/SCAFFOLD_CONTRACT.md", "CODEOWNERS", "CONTRIBUTING.md",
                    "AGENTS.md", "pyproject.toml", ".gitignore", ".githooks", "scripts/check.sh",
                    "scripts/audit.sh", "scripts/index.sh", ".claude/hooks/post_edit_check.py",
                    ".claude/hooks/post_edit_check.sh",
                    "audit/codebase_index.md", "tests/test_codebase_index.py",
                    "config/observation_boundary.json", "config/command_policy.json",
                    "config/quality_registry.json", "config/quality_registry.schema.json", "config/quality_registry.d",
                    "config/architecture_layers.json", "config/arch_baseline.json", "config/math_registry.json",
                    "scripts/ci_verdict.py", "scripts/local_checks.py",
                    "tests/test_ci_log_access.py", "tests/test_github_route_contract.py",
                    "tests/test_pre_tool_use_hook.py", "tests/test_observation_boundary_contract.py",
                ],
            }
        ),
    )
    write(
        root,
        ".github/workflows/ci.yml",
        "\n".join(
            [
                "merge_group:",
                "pull_request:",
                "python-lint:",
                "python-tests:",
                "python-coverage-floors:",
                "architecture:",
                "frontend:",
                "CI gate (all jobs green)",
                "ruff check .",
                "coverage report -m",
                "npm test",
                "npm run test:browser",
                "npm run build",
            ]
        ),
    )


def test_valid_scaffold_passes(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    assert ScaffoldValidator(tmp_path).validate() == []


def test_missing_required_file_is_reported(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    (tmp_path / "CLAUDE.md").unlink()
    assert any("CLAUDE.md" in item and "missing" in item for item in ScaffoldValidator(tmp_path).validate())


def test_missing_hook_target_is_reported(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    (tmp_path / ".claude/hooks/post_edit_check.sh").unlink()
    errors = ScaffoldValidator(tmp_path).validate()
    assert any("post_edit_check.sh" in item and "does not exist" in item for item in errors)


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


def test_missing_universal_pretool_registration_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    settings = json.loads((tmp_path / ".claude/settings.json").read_text())
    settings["hooks"].pop("PreToolUse")
    write(tmp_path, ".claude/settings.json", json.dumps(settings))
    assert any("PreToolUse" in item and "universal" in item for item in ScaffoldValidator(tmp_path).validate())


def test_unresolved_server_tool_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    contract = (tmp_path / ".claude/hooks/_gh_contract.py").read_text()
    marker = 'VERIFIED_SERVER_TOOLS: frozenset[str] = frozenset({\n'
    assert marker in contract
    contract = contract.replace(marker, marker + '        "new_server_tool",\n', 1)
    write(tmp_path, ".claude/hooks/_gh_contract.py", contract)
    assert any("lack an allow/deny decision" in item for item in ScaffoldValidator(tmp_path).validate())


def test_uncontracted_github_permission_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    settings = json.loads((tmp_path / ".claude/settings.json").read_text())
    settings["permissions"]["allow"].append("mcp__github__unreviewed_tool")
    write(tmp_path, ".claude/settings.json", json.dumps(settings))
    assert any("uncontracted GitHub tools" in item for item in ScaffoldValidator(tmp_path).validate())


def test_agent_frontmatter_fields_are_required(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    write(tmp_path, ".claude/agents/bad.md", "---\nname: bad\n---\n")
    errors = ScaffoldValidator(tmp_path).validate()
    assert any("description" in item and "required" in item for item in errors)


def test_read_only_agent_cannot_receive_write_tool(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    path = tmp_path / ".claude/agents/reviewer.md"
    content = path.read_text().replace(
        "tools: mcp__github__get_file_contents, mcp__github__search_code, mcp__github__pull_request_read",
        "tools: mcp__github__get_file_contents, mcp__github__search_code, mcp__github__pull_request_read, mcp__github__create_or_update_file",
    )
    write(tmp_path, ".claude/agents/reviewer.md", content)
    assert any("read-only agent must not receive" in item for item in ScaffoldValidator(tmp_path).validate())


def test_non_ci_agent_cannot_receive_bash(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    path = tmp_path / ".claude/agents/explorer.md"
    content = path.read_text().replace(
        "tools: mcp__github__get_file_contents, mcp__github__search_code",
        "tools: mcp__github__get_file_contents, mcp__github__search_code, Bash",
    )
    write(tmp_path, ".claude/agents/explorer.md", content)
    assert any("non-CI agent must not receive Bash" in item for item in ScaffoldValidator(tmp_path).validate())


def test_agent_tool_missing_from_active_permissions_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    path = tmp_path / ".claude/settings.json"
    settings = json.loads(path.read_text())
    settings["permissions"]["allow"].remove("mcp__github__search_code")
    write(tmp_path, ".claude/settings.json", json.dumps(settings))
    assert any("not enabled in settings.permissions.allow" in item for item in ScaffoldValidator(tmp_path).validate())


def test_agent_native_tools_are_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    write(
        tmp_path,
        ".claude/agents/unsafe.md",
        """---
name: unsafe
description: Native tools
tools: Read, Bash
model: haiku
---
""",
    )
    assert any("outside the enforced route contract" in item for item in ScaffoldValidator(tmp_path).validate())


def test_agent_local_checks_cannot_be_enabled(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    path = tmp_path / "config/command_policy.json"
    policy = json.loads(path.read_text())
    policy["local_checks"]["enabled"] = True
    write(tmp_path, "config/command_policy.json", json.dumps(policy))
    assert any("agent-local checks must remain disabled" in item for item in ScaffoldValidator(tmp_path).validate())


def test_wrong_repository_scope_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    path = tmp_path / "config/observation_boundary.json"
    config = json.loads(path.read_text())
    config["github_only_route"]["repository"] = "zulqarnain106612-cpu/Trade-Bot"
    write(tmp_path, "config/observation_boundary.json", json.dumps(config))
    assert any("repository" in item and "StringsWebVortex/Trade-Bot" in item for item in ScaffoldValidator(tmp_path).validate())


def test_unapproved_branch_base_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    path = tmp_path / "config/observation_boundary.json"
    config = json.loads(path.read_text())
    config["allowed_branch_bases"].append("release")
    write(tmp_path, "config/observation_boundary.json", json.dumps(config))
    assert any("branch creation must permit" in item for item in ScaffoldValidator(tmp_path).validate())


def test_missing_specialist_agent_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    (tmp_path / ".claude/agents/test-runner.md").unlink()
    assert any("test-runner" in item and "missing" in item for item in ScaffoldValidator(tmp_path).validate())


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


def test_missing_scaffold_gate_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    config_path = tmp_path / ".claude/skills/quality-engineering/qe.config.json"
    config = json.loads(config_path.read_text())
    config["gates"] = [gate for gate in config["gates"] if gate["id"] != "gate-scaffold-contract"]
    write(tmp_path, ".claude/skills/quality-engineering/qe.config.json", json.dumps(config))
    assert any("gate-scaffold-contract" in item and "missing" in item for item in ScaffoldValidator(tmp_path).validate())


def test_unregistered_scaffold_gate_runner_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    write(
        tmp_path,
        ".claude/skills/quality-engineering/scripts/qe_gate.py",
        '@_register("gate-registry-evidence")\ndef gate_registry_evidence(): pass\n',
    )
    assert any("gate-scaffold-contract" in item and "not registered" in item for item in ScaffoldValidator(tmp_path).validate())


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


def test_hook_command_with_unterminated_shell_quote_is_rejected(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    settings = json.loads((tmp_path / ".claude/settings.json").read_text())
    settings["hooks"]["PreCompact"][0]["hooks"][0]["command"] = (
        'python3 "$CLAUDE_PROJECT_DIR/.claude/hooks/precompact_checkpoint.py'
    )
    write(tmp_path, ".claude/settings.json", json.dumps(settings))
    assert any("invalid shell quoting" in item for item in ScaffoldValidator(tmp_path).validate())


def test_ci_workflow_requires_the_json_qe_gate(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    workflow = (tmp_path / ".github/workflows/ci.yml").read_text()
    write(tmp_path, ".github/workflows/ci.yml", workflow.replace("qe_gate.py --json\\n", ""))
    assert any("qe_gate.py --json" in item for item in ScaffoldValidator(tmp_path).validate())


def test_effective_codeowners_must_match_root_policy(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    write(tmp_path, ".github/CODEOWNERS", "* @owner\n")
    assert any("must exactly mirror" in item for item in ScaffoldValidator(tmp_path).validate())


def test_codeowners_rejects_global_wildcard_policy(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    policy = (tmp_path / "CODEOWNERS").read_text()
    policy += "* @owner\n"
    write(tmp_path, "CODEOWNERS", policy)
    write(tmp_path, ".github/CODEOWNERS", policy)
    assert any("global wildcard" in item for item in ScaffoldValidator(tmp_path).validate())


def test_codeowners_requires_protected_control_plane_rules(tmp_path: Path) -> None:
    valid_tree(tmp_path)
    policy = (tmp_path / "CODEOWNERS").read_text().replace("/scripts/prfail @owner\n", "")
    write(tmp_path, "CODEOWNERS", policy)
    write(tmp_path, ".github/CODEOWNERS", policy)
    assert any("required control-plane owner rule is missing: /scripts/prfail" in item for item in ScaffoldValidator(tmp_path).validate())
