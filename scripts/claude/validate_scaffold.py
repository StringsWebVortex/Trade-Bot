#!/usr/bin/env python3
"""Validate structural contracts and JSON Schemas for the Claude Code scaffold.

This command is read-only. It never executes commands declared in Claude settings
or QE configuration.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

REPOSITORY_MARKERS = ("CLAUDE.md", ".claude/settings.json", "pyproject.toml")
REQUIRED_FILES = (
    "CLAUDE.md",
    "AGENTS.md",
    "CONTRIBUTING.md",
    "CODEOWNERS",
    ".github/CODEOWNERS",
    ".mcp.json",
    ".github/workflows/ci.yml",
    ".github/workflows/ci-diagnostics.yml",
    ".github/workflows/codeql.yml",
    ".github/workflows/dependency-review.yml",
    ".github/workflows/pyre.yml",
    ".github/workflows/security.yml",
    ".github/workflows/workflow-lint.yml",
    ".claude/settings.json",
    ".claude/hooks/pre_tool_use.py",
    ".claude/hooks/_gh_contract.py",
    ".claude/hooks/observation_gate.py",
    ".claude/hooks/observation_failure.py",
    ".claude/hooks/quality_gate.py",
    ".claude/hooks/completion_gate.py",
    ".claude/hooks/precompact_checkpoint.py",
    ".claude/hooks/task_lifecycle.py",
    ".claude/hooks/post_edit_check.py",
    ".claude/hooks/post_edit_check.sh",
    ".claude/skills/quality-engineering/SKILL.md",
    ".claude/skills/quality-engineering/qe.config.json",
    ".claude/skills/quality-engineering/references/evidence-audit.md",
    ".claude/skills/quality-engineering/references/workflow.md",
    ".claude/skills/quality-engineering/schemas/qe_config.schema.json",
    ".claude/skills/quality-engineering/schemas/change_plan.schema.json",
    ".claude/skills/quality-engineering/scripts/qe_gate.py",
    ".claude/skills/quality-engineering/scripts/qe_new_requirement.py",
    ".claude/skills/quality-engineering/scripts/qe_evidence.py",
    ".claude/skills/quality-engineering/scripts/qe_registry_refs.py",
    "config/command_policy.json",
    "config/command_policy.schema.json",
    "config/observation_boundary.json",
    "config/observation_boundary.schema.json",
    "config/quality_registry.json",
    "config/quality_registry.schema.json",
    "config/quality_registry.d/REG-1712.json",
    "config/arch_baseline.json",
    "scripts/claude/validate_scaffold.py",
    "scripts/architecture/validate_arch.py",
    "scripts/arch_gate.sh",
    "scripts/generate_quality_docs.py",
    "docs/quality/REQUIREMENTS_TRACEABILITY.md",
    "docs/quality/change-plans/PR559-agent-scaffold-hardening.json",
    "src/agent_control/__init__.py",
    "src/agent_control/branch_audit.py",
    "src/agent_control/cli.py",
    "src/agent_control/completion.py",
    "src/agent_control/git_safety.py",
    "src/agent_control/gitstate.py",
    "src/agent_control/hook_protocol.py",
    "src/agent_control/hooks.py",
    "src/agent_control/model.py",
    "src/agent_control/reliability.py",
    "src/agent_control/store.py",
    "src/agent_control/workspace.py",
    "src/quality/__init__.py",
    "src/quality/registry.py",
    "tests/agent_control/__init__.py",
    "tests/agent_control/conftest.py",
    "tests/agent_control/test_branch_audit.py",
    "tests/agent_control/test_cli.py",
    "tests/agent_control/test_completion.py",
    "tests/agent_control/test_git_safety.py",
    "tests/agent_control/test_gitstate.py",
    "tests/agent_control/test_hook_protocol.py",
    "tests/agent_control/test_hooks.py",
    "tests/agent_control/test_model.py",
    "tests/agent_control/test_reliability.py",
    "tests/agent_control/test_store.py",
    "tests/agent_control/test_workspace.py",
    "tests/claude/__init__.py",
    "tests/claude/test_quality_gate.py",
    "tests/claude/test_scaffold_validator.py",
    "tests/quality/__init__.py",
    "tests/quality/test_qe_evidence.py",
    "tests/quality/test_qe_id_allocation.py",
    "tests/quality/test_qe_skill.py",
    "tests/quality/test_quality_docs_in_sync.py",
    "tests/quality/test_quality_registry.py",
    "tests/quality/test_quality_registry_schema.py",
    "tests/quality/test_registry_entry_files.py",
    "tests/test_github_route_contract.py",
    "tests/test_observation_boundary_contract.py",
    "tests/test_pre_tool_use_hook.py",
    "tests/test_ci_log_access.py",
    "tests/test_arch_ignore_scoping.py",
    "tests/test_arch_baseline_is_current.py",
    "tests/test_crypto_architect_skill.py",
    "Dockerfile",
    "pyproject.toml",
    "requirements.txt",
    "requirements-dev.txt",
    "requirements-pyre.txt",
    ".pyre_configuration",
    ".python-version",
)
REQUIRED_AGENT_FILES = (
    "async-security-reviewer.md",
    "auditor.md",
    "context-gatherer.md",
    "debugger.md",
    "editor.md",
    "explorer.md",
    "fixer.md",
    "reviewer.md",
    "test-runner.md",
)
HOOK_PATH_PATTERN = re.compile(r"\.claude/hooks/[A-Za-z0-9_.-]+")


class ScaffoldValidator:
    """Collect deterministic scaffold violations without mutating the tree."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.errors: list[str] = []

    def error(self, location: str, message: str) -> None:
        self.errors.append(f"{location}: {message}")

    def repo_file(self, value: Any, location: str) -> Path | None:
        if not isinstance(value, str) or not value.strip():
            self.error(location, "expected a non-empty repository-relative path")
            return None
        candidate = Path(value)
        if candidate.is_absolute():
            self.error(location, f"absolute paths are forbidden: {value}")
            return None
        resolved = (self.root / candidate).resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError:
            self.error(location, f"path escapes repository root: {value}")
            return None
        if not resolved.is_file():
            self.error(location, f"referenced file does not exist: {value}")
            return None
        return resolved

    def read_json(self, relative: str) -> dict[str, Any] | None:
        path = self.root / relative
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            self.error(relative, f"cannot read file: {exc}")
            return None
        except json.JSONDecodeError as exc:
            self.error(relative, f"invalid JSON at line {exc.lineno}, column {exc.colno}")
            return None
        if not isinstance(data, dict):
            self.error(relative, "top-level JSON value must be an object")
            return None
        return data

    @staticmethod
    def frontmatter(path: Path) -> dict[str, str] | None:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return None
        lines = text.splitlines()
        if not lines or lines[0].strip() != "---":
            return None
        try:
            end = lines.index("---", 1)
        except ValueError:
            return None
        metadata: dict[str, str] = {}
        for line in lines[1:end]:
            if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
                continue
            key, value = line.split(":", 1)
            metadata[key.strip()] = value.strip().strip("'\\\"")
        return metadata

    def check_required_files(self) -> None:
        for relative in REQUIRED_FILES:
            if not (self.root / relative).is_file():
                self.error(relative, "required scaffold file is missing")
        agents = self.root / ".claude/agents"
        if not agents.is_dir() or not any(agents.glob("*.md")):
            self.error(".claude/agents", "at least one agent Markdown file is required")
        for filename in REQUIRED_AGENT_FILES:
            if not (agents / filename).is_file():
                self.error(f".claude/agents/{filename}", "required agent role is missing")
        hooks = self.root / ".claude/hooks"
        if not hooks.is_dir():
            self.error(".claude/hooks", "hook directory is required")

    def check_settings(self) -> None:
        settings_path = self.root / ".claude/settings.json"
        if not settings_path.is_file():
            return
        settings = self.read_json(".claude/settings.json")
        if settings is None:
            return
        hooks = settings.get("hooks")
        if not isinstance(hooks, dict) or not hooks:
            self.error(".claude/settings.json", "hooks must be a non-empty object")
            return
        required_hooks = {
            "PreToolUse": ("pre_tool_use.py",),
            "PostToolUse": ("observation_gate.py", "quality_gate.py", "task_lifecycle.py"),
            "PostToolUseFailure": ("observation_failure.py",),
            "Stop": ("completion_gate.py",),
            "PreCompact": ("precompact_checkpoint.py",),
            "SessionStart": ("task_lifecycle.py",),
        }
        for event, required_names in required_hooks.items():
            entries = hooks.get(event)
            if not isinstance(entries, list):
                self.error(
                    f".claude/settings.json:hooks.{event}",
                    "required lifecycle event is not registered",
                )
                continue
            commands = [
                command.get("command", "")
                for entry in entries
                if isinstance(entry, dict)
                for command in entry.get("hooks", [])
                if isinstance(command, dict)
            ]
            for filename in required_names:
                if not any(filename in command for command in commands):
                    self.error(
                        f".claude/settings.json:hooks.{event}",
                        f"required hook {filename!r} is not wired",
                    )
        permissions = settings.get("permissions")
        if not isinstance(permissions, dict):
            self.error(".claude/settings.json:permissions", "permissions object is required")
        else:
            denied = set(permissions.get("deny", []))
            allowed = set(permissions.get("allow", []))
            for name in (
                "Read",
                "Write",
                "Edit",
                "MultiEdit",
                "NotebookRead",
                "NotebookEdit",
                "Glob",
                "Grep",
                "LS",
                "PowerShell",
                "Monitor",
                "WebFetch",
                "WebSearch",
                "CronCreate",
                "RemoteTrigger",
                "ScheduleWakeup",
                "mcp__github__subscribe_pr_activity",
            ):
                if name not in denied:
                    self.error(
                        ".claude/settings.json:permissions.deny",
                        f"required denial {name!r} is missing",
                    )
            bash_allow = {
                rule for rule in allowed if isinstance(rule, str) and rule.startswith("Bash(")
            }
            if bash_allow != {"Bash(./scripts/prfail --pr *)"}:
                self.error(
                    ".claude/settings.json:permissions.allow",
                    "only the exact prfail CI diagnostic command may be allowed through Bash",
                )
            for name in (
                "Bash(./scripts/prfail --pr *)",
                "mcp__github__get_file_contents",
                "mcp__github__search_code",
                "mcp__github__create_or_update_file",
                "mcp__github__create_branch",
                "mcp__github__create_pull_request",
                "mcp__github__pull_request_read",
            ):
                if name not in allowed:
                    self.error(
                        ".claude/settings.json:permissions.allow",
                        f"required allow rule {name!r} is missing",
                    )
        for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
            entries = hooks.get(event, [])
            if not isinstance(entries, list) or not any(
                isinstance(entry, dict) and entry.get("matcher") == "*" for entry in entries
            ):
                self.error(
                    f".claude/settings.json:hooks.{event}",
                    "universal observation/enforcement matcher '*' is required",
                )
        post_entries = hooks.get("PostToolUse", [])
        if any(
            isinstance(entry, dict)
            and re.search(
                r"(?:^|\|)(?:Write|Edit|MultiEdit)(?:\||$)", str(entry.get("matcher", ""))
            )
            for entry in post_entries
        ):
            self.error(
                ".claude/settings.json:hooks.PostToolUse",
                "native edit hooks are not part of the GitHub-only agent route",
            )
        if not any(
            isinstance(entry, dict)
            and "mcp__github__create_or_update_file" in str(entry.get("matcher", ""))
            and any(
                isinstance(item, dict) and "quality_gate.py" in str(item.get("command", ""))
                for item in entry.get("hooks", [])
            )
            for entry in post_entries
        ):
            self.error(
                ".claude/settings.json:hooks.PostToolUse",
                "remote GitHub writes must trigger quality_gate.py",
            )
        for event, matchers in hooks.items():
            location = f".claude/settings.json:hooks.{event}"
            if not isinstance(matchers, list) or not matchers:
                self.error(location, "event must contain at least one matcher")
                continue
            for index, matcher in enumerate(matchers):
                item_location = f"{location}[{index}]"
                if not isinstance(matcher, dict):
                    self.error(item_location, "matcher must be an object")
                    continue
                if not isinstance(matcher.get("matcher"), str) or not matcher["matcher"].strip():
                    self.error(item_location, "matcher must be a non-empty string")
                commands = matcher.get("hooks")
                if not isinstance(commands, list) or not commands:
                    self.error(item_location, "hooks must be a non-empty array")
                    continue
                for command_index, command in enumerate(commands):
                    command_location = f"{item_location}.hooks[{command_index}]"
                    if not isinstance(command, dict) or command.get("type") != "command":
                        self.error(command_location, 'hook must be an object with type "command"')
                        continue
                    command_text = command.get("command")
                    if not isinstance(command_text, str) or not command_text.strip():
                        self.error(command_location, "command must be a non-empty string")
                        continue
                    references = HOOK_PATH_PATTERN.findall(command_text)
                    if not references:
                        self.error(
                            command_location,
                            "command must reference a repository .claude/hooks file",
                        )
                    for reference in references:
                        self.repo_file(reference, command_location)

    def check_policy_configs(self) -> None:
        pairs = (
            ("config/command_policy.json", "config/command_policy.schema.json"),
            ("config/observation_boundary.json", "config/observation_boundary.schema.json"),
        )
        instances: dict[str, dict[str, Any]] = {}
        try:
            import jsonschema
        except ImportError:
            self.error(
                "config", "jsonschema is required for command and observation policy validation"
            )
            return
        for instance_path, schema_path in pairs:
            instance = self.read_json(instance_path)
            schema = self.read_json(schema_path)
            if instance is None or schema is None:
                continue
            instances[instance_path] = instance
            try:
                jsonschema.Draft202012Validator.check_schema(schema)
                errors = sorted(
                    jsonschema.Draft202012Validator(schema).iter_errors(instance),
                    key=lambda error: (list(error.path), error.message),
                )
                for error in errors:
                    location = "/".join(str(part) for part in error.path) or "<root>"
                    self.error(instance_path, f"schema violation at {location}: {error.message}")
            except (jsonschema.SchemaError, TypeError) as exc:
                self.error(schema_path, f"invalid JSON Schema: {exc}")

        command = instances.get("config/command_policy.json", {})
        observation = instances.get("config/observation_boundary.json", {})
        if not isinstance(command, dict):
            command = {}
        if not isinstance(observation, dict):
            observation = {}
        route = command.get("github_route", {})
        obs_route = observation.get("github_only_route", {})
        if not isinstance(route, dict):
            route = {}
        if not isinstance(obs_route, dict):
            obs_route = {}
        repository = route.get("repository")
        if repository != "StringsWebVortex/Trade-Bot" or obs_route.get("repository") != repository:
            self.error(
                "config",
                "command and observation policies must authorize only StringsWebVortex/Trade-Bot",
            )
        if command.get("enforcement") != "block":
            self.error("config/command_policy.json", "enforcement must remain fail-closed")
        local = command.get("local_checks", {})
        if (
            not isinstance(local, dict)
            or local.get("enabled") is not False
            or local.get("github_only") is not True
        ):
            self.error(
                "config/command_policy.json",
                "local checks must be disabled and GitHub Actions must be authoritative",
            )
        limits = observation.get("limits", {})
        if not isinstance(limits, dict) or limits.get("max_source_lines", 0) > 80:
            self.error(
                "config/observation_boundary.json", "source reads must remain capped at 80 lines"
            )
        if observation.get("max_read_lines", 0) > 80:
            self.error(
                "config/observation_boundary.json",
                "native read limit must remain capped at 80 lines",
            )
        paths = observation.get("protected_boundary_paths", [])
        if not isinstance(paths, list):
            paths = []
        for required in (
            "CODEOWNERS",
            ".claude/settings.json",
            "config/command_policy.json",
            "config/observation_boundary.json",
            ".github/workflows",
            "src/agent_control",
            "src/quality",
            ".claude/skills/quality-engineering",
            "config/quality_registry.d",
            "tests/agent_control",
            "tests/quality",
            "tests/claude",
            "docs/quality",
        ):
            if required not in paths:
                self.error(
                    "config/observation_boundary.json", f"protected path {required!r} is missing"
                )
        patterns = observation.get("mcp_read_tool_patterns", [])
        if not isinstance(patterns, list):
            patterns = []
        if not any(isinstance(item, str) and item == "get_file_contents$" for item in patterns):
            self.error(
                "config/observation_boundary.json",
                "bounded GitHub file-read tool pattern is missing",
            )
        ci_access = command.get("ci_log_access", {})
        allowed = ci_access.get("allowed_patterns", []) if isinstance(ci_access, dict) else []
        if not isinstance(allowed, list):
            allowed = []
        expected = r"^\s*\./scripts/prfail\s+--pr\s+[1-9][0-9]*\s*$"
        if expected not in allowed:
            self.error(
                "config/command_policy.json",
                "only the exact prfail command may retrieve CI diagnostics",
            )

    def check_agents(self) -> None:
        directory = self.root / ".claude/agents"
        if not directory.is_dir():
            return
        seen: set[str] = set()
        for path in sorted(directory.glob("*.md")):
            relative = path.relative_to(self.root).as_posix()
            metadata = self.frontmatter(path)
            if metadata is None:
                self.error(relative, "missing or malformed YAML frontmatter")
                continue
            for field in ("name", "description", "tools", "model"):
                if not metadata.get(field, "").strip():
                    self.error(relative, f"frontmatter field {field!r} is required")
            name = metadata.get("name", "").strip()
            if name and name in seen:
                self.error(relative, f"duplicate agent name: {name}")
            seen.add(name)
            tools = {item.strip() for item in metadata.get("tools", "").split(",") if item.strip()}
            allowed_tools = {
                "Bash",
                "mcp__github__get_file_contents",
                "mcp__github__search_code",
                "mcp__github__pull_request_read",
                "mcp__github__create_or_update_file",
                "mcp__github__create_branch",
                "mcp__github__create_pull_request",
            }
            for tool in sorted(tools - allowed_tools):
                self.error(relative, f"agent tool {tool!r} is outside the GitHub-only allowlist")
            settings = self.read_json(".claude/settings.json") or {}
            permissions = settings.get("permissions", {}) if isinstance(settings, dict) else {}
            configured_allow = (
                set(permissions.get("allow", [])) if isinstance(permissions, dict) else set()
            )
            for tool in sorted(
                item for item in tools if item.startswith("mcp__") and item not in configured_allow
            ):
                self.error(
                    relative, f"agent GitHub tool {tool!r} is not enabled in settings permissions"
                )
            write_tools = {"mcp__github__create_or_update_file", "mcp__github__create_branch"}
            read_only = {
                "explorer",
                "auditor",
                "async-security-reviewer",
                "test-runner",
                "context-gatherer",
                "reviewer",
            }
            if name in read_only and tools & write_tools:
                self.error(relative, "read-only agent must not receive GitHub write tools")
            if name in {"fixer", "debugger", "editor"} and not write_tools.issubset(tools):
                self.error(
                    relative, "write-capable agent must receive feature-branch and file-write tools"
                )
            if "Bash" in tools:
                body = path.read_text(encoding="utf-8").split("---", 2)[-1].lower()
                if "./scripts/prfail --pr" not in body:
                    self.error(
                        relative, "Bash-capable agent must be restricted to the prfail report route"
                    )
                for forbidden in (
                    "scripts/check.sh",
                    "scripts/audit.sh",
                    "apply_ci_patch.py",
                    "pytest ",
                    "ruff check",
                    "mypy ",
                    "npm run",
                    "git commit",
                    "git push",
                ):
                    if forbidden in body:
                        self.error(
                            relative,
                            f"Bash-capable agent references forbidden local command {forbidden!r}",
                        )

    def check_skill(self) -> None:
        relative = ".claude/skills/quality-engineering/SKILL.md"
        path = self.root / relative
        if path.is_file():
            metadata = self.frontmatter(path)
            if metadata is None:
                self.error(relative, "missing or malformed YAML frontmatter")
            else:
                for field in ("name", "description"):
                    if not metadata.get(field, "").strip():
                        self.error(relative, f"frontmatter field {field!r} is required")

    def check_qe_config(self) -> None:
        config_path = ".claude/skills/quality-engineering/qe.config.json"
        schema_path = ".claude/skills/quality-engineering/schemas/qe_config.schema.json"
        config = self.read_json(config_path) if (self.root / config_path).is_file() else None
        schema = self.read_json(schema_path) if (self.root / schema_path).is_file() else None
        if schema is not None:
            if not isinstance(schema.get("$schema"), str) or not schema["$schema"]:
                self.error(schema_path, "$schema declaration is required")
            if schema.get("type") != "object":
                self.error(schema_path, 'root schema type must be "object"')
            if not isinstance(schema.get("required"), list) or not schema["required"]:
                self.error(schema_path, "root schema must declare required properties")
        if config is None:
            return
        change_schema_path = ".claude/skills/quality-engineering/schemas/change_plan.schema.json"
        change_schema = (
            self.read_json(change_schema_path)
            if (self.root / change_schema_path).is_file()
            else None
        )
        try:
            import jsonschema
        except ImportError:
            self.error(config_path, "jsonschema is required for authentic schema validation")
        else:
            for candidate_path, candidate_schema, candidate in (
                (schema_path, schema, config),
                (change_schema_path, change_schema, None),
            ):
                if candidate_schema is None:
                    continue
                try:
                    validator_class: Any = jsonschema.validators.validator_for(candidate_schema)
                    validator_class.check_schema(candidate_schema)
                    if candidate is not None:
                        errors = sorted(
                            validator_class(candidate_schema).iter_errors(candidate),
                            key=lambda error: (list(error.path), error.message),
                        )
                        for error in errors:
                            location = "/".join(str(part) for part in error.path) or "<root>"
                            self.error(
                                candidate_path, f"schema violation at {location}: {error.message}"
                            )
                except (jsonschema.SchemaError, TypeError) as exc:
                    self.error(candidate_path, f"invalid JSON Schema: {exc}")
        for key in ("version", "name", "gates", "never", "registry"):
            if key not in config:
                self.error(config_path, f"required property {key!r} is missing")
        gates = config.get("gates")
        if not isinstance(gates, list):
            self.error(config_path, "gates must be an array")
            gates = []
        seen_gate_ids: set[str] = set()
        for index, gate in enumerate(gates):
            location = f"{config_path}:gates[{index}]"
            if not isinstance(gate, dict):
                self.error(location, "gate must be an object")
                continue
            gate_id = gate.get("id")
            if not isinstance(gate_id, str) or not gate_id.strip():
                self.error(location, "gate id must be a non-empty string")
            elif gate_id in seen_gate_ids:
                self.error(location, f"duplicate gate id: {gate_id}")
            else:
                seen_gate_ids.add(gate_id)
            for key in ("why", "command"):
                if not isinstance(gate.get(key), str) or not gate[key].strip():
                    self.error(location, f"{key} must be a non-empty string")
            if not isinstance(gate.get("blocking"), bool):
                self.error(location, "blocking must be a boolean")
            command = gate.get("command")
            if isinstance(command, str):
                match = re.match(r"^([A-Za-z0-9_./-]+)", command.strip())
                if match and ("/" in match.group(1) or match.group(1).endswith(".py")):
                    self.repo_file(match.group(1), f"{location}.command")
        registry = config.get("registry")
        if not isinstance(registry, dict):
            self.error(config_path, "registry must be an object")
            return
        for key in ("path", "schema", "loader"):
            self.repo_file(registry.get(key), f"{config_path}:registry.{key}")
        generated = registry.get("generated_docs")
        if not isinstance(generated, list):
            self.error(config_path, "registry.generated_docs must be an array")
        else:
            for index, item in enumerate(generated):
                location = f"{config_path}:registry.generated_docs[{index}]"
                if not isinstance(item, dict):
                    self.error(location, "entry must be an object")
                    continue
                self.repo_file(item.get("generator"), f"{location}.generator")
                self.repo_file(item.get("doc"), f"{location}.doc")
        if not isinstance(registry.get("id_prefixes"), dict) or not registry["id_prefixes"]:
            self.error(config_path, "registry.id_prefixes must be a non-empty object")

    def check_runtime_hook_syntax(self) -> None:
        hooks = self.root / ".claude/hooks"
        if hooks.is_dir():
            for path in sorted(hooks.glob("*.py")):
                relative = path.relative_to(self.root).as_posix()
                try:
                    ast.parse(path.read_text(encoding="utf-8"), filename=relative)
                except (OSError, SyntaxError) as exc:
                    self.error(relative, f"hook Python syntax is invalid: {exc}")
        protocol = self.root / "src/agent_control/hook_protocol.py"
        if protocol.is_file():
            source = protocol.read_text(encoding="utf-8")
            for name in ("stop", "precompact", "session-start", "post-bash"):
                if f'"{name}"' not in source:
                    self.error(
                        "src/agent_control/hook_protocol.py",
                        f"hook protocol {name!r} is not registered",
                    )

    def validate(self) -> list[str]:
        self.check_required_files()
        self.check_settings()
        self.check_policy_configs()
        self.check_agents()
        self.check_skill()
        self.check_qe_config()
        self.check_runtime_hook_syntax()
        return sorted(set(self.errors))


def find_root(start: Path) -> Path | None:
    current = start.resolve()
    for candidate in (current, *current.parents):
        if all((candidate / marker).exists() for marker in REPOSITORY_MARKERS):
            return candidate
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="repository root (auto-detected by default)")
    args = parser.parse_args(argv)
    root = args.root.resolve() if args.root else find_root(Path(__file__).parent)
    if root is None or not root.is_dir():
        print("ERROR: repository root not found; pass --root explicitly", file=sys.stderr)
        return 2
    errors = ScaffoldValidator(root).validate()
    if errors:
        print(f"Claude scaffold validation: FAIL ({len(errors)} issue(s))")
        for error in errors:
            print(f"- {error}")
        return 1
    print("Claude scaffold validation: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
