#!/usr/bin/env python3
"""Read-only structural and wiring validator for the Claude agent scaffold."""
from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
from pathlib import Path
from typing import Any

REPOSITORY_MARKERS = ("CLAUDE.md", ".claude/settings.json", "pyproject.toml")
REQUIRED_AGENT_NAMES = frozenset({
    "async-security-reviewer", "auditor", "context-gatherer", "debugger", "editor",
    "explorer", "fixer", "reviewer", "test-runner",
})
AGENT_TOOL_ALLOWLIST = frozenset({
    "mcp__github__get_file_contents", "mcp__github__search_code",
    "mcp__github__pull_request_read", "mcp__github__create_or_update_file", "Bash",
})
READ_ONLY_AGENT_TOOLS = frozenset({"mcp__github__get_file_contents", "mcp__github__search_code"})
REQUIRED_FILES = (
    "CLAUDE.md",
    "CODEOWNERS",
    ".github/CODEOWNERS",
    "audit/codebase_index.md",
    "scripts/index.sh",
    "tests/test_codebase_index.py",
    ".claude/settings.json",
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
    ".claude/skills/quality-engineering/SKILL.md",
    ".claude/skills/quality-engineering/qe.config.json",
    ".claude/skills/quality-engineering/schemas/qe_config.schema.json",
    ".claude/skills/quality-engineering/schemas/change_plan.schema.json",
    ".claude/skills/quality-engineering/scripts/qe_gate.py",
    ".claude/skills/quality-engineering/scripts/qe_new_requirement.py",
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
)
HOOK_PATH_PATTERN = re.compile(r"\.claude/hooks/[A-Za-z0-9_.-]+")
REQUIRED_CODEOWNER_PATTERNS = frozenset({
    "/.claude/", "/CLAUDE.md", "/.github/CODEOWNERS", "/.github/workflows/",
    "/.githooks/", "/config/command_policy.json", "/config/observation_boundary.json",
    "/config/quality_registry.d/", "/src/agent_control/", "/tests/claude/",
    "/scripts/claude/", "/scripts/prfail", "/scripts/ci_diagnostics.py",
    "/scripts/apply_ci_patch.py",
})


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
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return None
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
            metadata[key.strip()] = value.strip().strip("'\"")
        return metadata

    def check_required_files(self) -> None:
        for relative in REQUIRED_FILES:
            if not (self.root / relative).is_file():
                self.error(relative, "required scaffold file is missing")
        agents = self.root / ".claude/agents"
        if not agents.is_dir() or not any(agents.glob("*.md")):
            self.error(".claude/agents", "at least one agent Markdown file is required")
        hooks = self.root / ".claude/hooks"
        if not hooks.is_dir():
            self.error(".claude/hooks", "hook directory is required")

    def _check_tool_inventory(self, settings: dict[str, Any]) -> None:
        relative = ".claude/hooks/_gh_contract.py"
        path = self.root / relative
        try:
            source = path.read_text(encoding="utf-8")
        except OSError as exc:
            self.error(relative, f"cannot read tool contract: {exc}")
            return

        def mapping_keys(name: str) -> set[str]:
            match = re.search(
                rf"{name}\s*:\s*dict\[[^\]]+\]\s*=\s*\{{([\s\S]*?)\n\}}",
                source,
            )
            if not match:
                self.error(relative, f"{name} mapping is missing or not a literal mapping")
                return set()
            return set(re.findall(r'^\s*"([^"]+)"\s*:', match.group(1), re.MULTILINE))

        contracts = mapping_keys("CONTRACTS")
        denied = mapping_keys("DENIED_TOOLS")
        inventory_match = re.search(
            r"VERIFIED_SERVER_TOOLS\s*:\s*frozenset\[str\]\s*=\s*frozenset\(\s*\{([\s\S]*?)\n\s*\}\s*\)",
            source,
        )
        if not inventory_match:
            self.error(relative, "VERIFIED_SERVER_TOOLS must be an independently pinned literal inventory")
            inventory: set[str] = set()
        else:
            inventory = set(
                re.findall(r'^\s*"([^"]+)"\s*,?\s*$', inventory_match.group(1), re.MULTILINE)
            )
        if contracts & denied:
            self.error(relative, f"tools cannot be both contracted and denied: {sorted(contracts & denied)}")
        if (contracts | denied) - inventory:
            self.error(relative, f"contract decisions contain unverified tools: {sorted((contracts | denied) - inventory)}")
        if inventory - (contracts | denied):
            self.error(relative, f"verified tools lack an allow/deny decision: {sorted(inventory - (contracts | denied))}")

        permissions = settings.get("permissions", {})
        allow = permissions.get("allow", []) if isinstance(permissions, dict) else []
        allow_set = set(allow) if isinstance(allow, list) else set()
        expected = {f"mcp__github__{tool}" for tool in contracts}
        if expected - allow_set:
            self.error(".claude/settings.json:permissions.allow", f"contracted GitHub tools are not explicitly allowed: {sorted(expected - allow_set)}")
        unexpected = {item for item in allow_set if item.startswith("mcp__github__")} - expected
        if unexpected:
            self.error(".claude/settings.json:permissions.allow", f"uncontracted GitHub tools are allowed: {sorted(unexpected)}")

    def check_settings(self) -> None:
        relative = ".claude/settings.json"
        settings_path = self.root / relative
        if not settings_path.is_file():
            return
        settings = self.read_json(relative)
        if settings is None:
            return
        hooks = settings.get("hooks")
        if not isinstance(hooks, dict) or not hooks:
            self.error(relative, "hooks must be a non-empty object")
            return

        for event, matchers in hooks.items():
            location = f"{relative}:hooks.{event}"
            if not isinstance(matchers, list) or not matchers:
                self.error(location, "event must contain at least one matcher")
                continue
            for index, matcher in enumerate(matchers):
                item_location = f"{location}[{index}]"
                if not isinstance(matcher, dict):
                    self.error(item_location, "matcher must be an object")
                    continue
                if event == "Stop":
                    if "matcher" in matcher:
                        self.error(item_location, "Stop does not support a matcher; omit the matcher field")
                elif not isinstance(matcher.get("matcher"), str) or not matcher["matcher"].strip():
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
                    try:
                        shlex.split(command_text)
                    except ValueError as exc:
                        self.error(command_location, f"command has invalid shell quoting: {exc}")
                    references = HOOK_PATH_PATTERN.findall(command_text)
                    if not references:
                        self.error(command_location, "command must reference a repository .claude/hooks file")
                    for reference in references:
                        self.repo_file(reference, command_location)

        required_hooks = {
            "PreToolUse": ("*", "pre_tool_use.py"),
            "PostToolUse": ("*", "observation_gate.py"),
            "PostToolUseFailure": ("*", "observation_failure.py"),
            "SessionStart": ("*", "task_lifecycle.py session-start"),
            "PreCompact": ("*", "precompact_checkpoint.py"),
            "Stop": (None, "completion_gate.py"),
        }
        for event, (required_matcher, script) in required_hooks.items():
            entries = hooks.get(event, [])
            wired = any(
                isinstance(entry, dict)
                and (
                    entry.get("matcher") == required_matcher
                    if required_matcher is not None
                    else "matcher" not in entry
                )
                and any(
                    isinstance(item, dict) and script in str(item.get("command", ""))
                    for item in entry.get("hooks", [])
                )
                for entry in entries if isinstance(entries, list)
            )
            if not wired:
                detail = (
                    f"universal PreToolUse hook for {script} is not registered"
                    if event == "PreToolUse"
                    else f"required hook for {script} is not registered"
                )
                self.error(f"{relative}:hooks.{event}", detail)

        bash_lifecycle = any(
            isinstance(entry, dict)
            and entry.get("matcher") == "Bash"
            and any(
                isinstance(item, dict)
                and "task_lifecycle.py post-bash" in str(item.get("command", ""))
                for item in entry.get("hooks", [])
            )
            for entry in hooks.get("PostToolUse", [])
        )
        if not bash_lifecycle:
            self.error(f"{relative}:hooks.PostToolUse", "Bash task-lifecycle hook is required")

        required_tool_hooks = (
            ("mcp__github__create_or_update_file", "post_edit_check.sh"),
            ("*", "quality_gate.py"),
        )
        for matcher_name, script in required_tool_hooks:
            wired = any(
                isinstance(entry, dict)
                and entry.get("matcher") == matcher_name
                and any(
                    isinstance(item, dict) and script in str(item.get("command", ""))
                    for item in entry.get("hooks", [])
                )
                for entry in hooks.get("PostToolUse", [])
            )
            if not wired:
                qualifier = "universal " if matcher_name == "*" else ""
                self.error(f"{relative}:hooks.PostToolUse", f"required {qualifier}hook for {script} is not registered")

        permissions = settings.get("permissions")
        if not isinstance(permissions, dict):
            self.error(relative, "permissions object is required")
        else:
            allow = permissions.get("allow")
            deny = permissions.get("deny")
            if not isinstance(allow, list) or not isinstance(deny, list):
                self.error(f"{relative}:permissions", "allow and deny must be arrays")
            else:
                denied = set(deny)
                for tool in ("Read", "Write", "Edit", "Glob", "Grep", "LS", "WebFetch", "WebSearch"):
                    if tool not in denied:
                        self.error(f"{relative}:permissions.deny", f"native tool {tool} must be denied")
                for tool in ("mcp__remote-devices__*", "mcp__Desktop_Commander__*", "mcp__vscode-debug__*"):
                    if tool not in denied:
                        self.error(f"{relative}:permissions.deny", f"unmanaged namespace {tool} must be denied")
                for tool in ("ScheduleWakeup", "CronCreate", "RemoteTrigger", "mcp__github__subscribe_pr_activity"):
                    if tool not in denied:
                        self.error(f"{relative}:permissions.deny", f"unattended tool {tool} must be denied")
                if "Bash" in denied:
                    self.error(f"{relative}:permissions.deny", "bare Bash denial would override the approved report route")
                allowed = set(allow)
                if "Task" not in allowed:
                    self.error(f"{relative}:permissions.allow", "Task must be explicitly allowed for the nine specialized subagents")
                for rule in ("Bash(./scripts/prfail --pr *)", "Bash(python3 scripts/apply_ci_patch.py *)"):
                    if rule not in allowed:
                        self.error(f"{relative}:permissions.allow", f"required bounded shell route is missing: {rule}")
        self._check_tool_inventory(settings)

    def check_agents(self) -> None:
        directory = self.root / ".claude/agents"
        if not directory.is_dir():
            return
        settings_path = self.root / ".claude/settings.json"
        try:
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            permission_allow = set(settings.get("permissions", {}).get("allow", []))
        except (OSError, json.JSONDecodeError, AttributeError, TypeError):
            permission_allow = set()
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
            unknown = tools - AGENT_TOOL_ALLOWLIST
            if unknown:
                self.error(relative, f"agent requests tools outside the enforced route contract: {sorted(unknown)}")
            if not READ_ONLY_AGENT_TOOLS <= tools:
                self.error(relative, "agent must have both bounded GitHub file-read and repository-scoped search tools")
            for tool in tools:
                if tool == "Bash":
                    if "Bash(./scripts/prfail --pr *)" not in permission_allow:
                        self.error(relative, "Bash agent access requires the exact PR verdict command permission")
                elif tool not in permission_allow:
                    self.error(relative, f"agent tool {tool!r} is not enabled in settings.permissions.allow")
            if name and name != path.stem:
                self.error(relative, "agent frontmatter name must match its filename")
            write_tool = "mcp__github__create_or_update_file"
            if name in {"editor", "fixer", "debugger"} and write_tool not in tools:
                self.error(relative, "editing agent must use the SHA-bound GitHub file-write route")
            if name not in {"editor", "fixer", "debugger"} and write_tool in tools:
                self.error(relative, "read-only agent must not receive the GitHub file-write tool")
            if name in {"debugger", "fixer", "test-runner"} and "Bash" not in tools:
                self.error(relative, "CI reporting agent must have the exact prfail Bash route")
            if name not in {"debugger", "fixer", "test-runner"} and "Bash" in tools:
                self.error(relative, "non-CI agent must not receive Bash")
            if name in {"auditor", "reviewer"} and "mcp__github__pull_request_read" not in tools:
                self.error(relative, "PR review agent must have scoped PR metadata access")
            if name not in {"auditor", "reviewer"} and "mcp__github__pull_request_read" in tools:
                self.error(relative, "non-review agent must not receive PR metadata access")
        missing_agents = REQUIRED_AGENT_NAMES - seen
        if missing_agents:
            self.error(".claude/agents", f"required specialist agents are missing: {sorted(missing_agents)}")

    def check_skill(self) -> None:
        relative = ".claude/skills/quality-engineering/SKILL.md"
        path = self.root / relative
        if not path.is_file():
            return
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
        required_gate_ids = {"gate-scaffold-contract", "gate-registry-evidence"}
        missing_gate_ids = required_gate_ids - seen_gate_ids
        if missing_gate_ids:
            self.error(config_path, f"blocking QE gates are missing: {sorted(missing_gate_ids)}")
        for gate in gates:
            if isinstance(gate, dict) and gate.get("id") in required_gate_ids:
                if gate.get("blocking") is not True:
                    self.error(config_path, f"{gate.get('id')} must be blocking")
                if gate.get("id") not in str(gate.get("command", "")):
                    self.error(config_path, f"{gate.get('id')} command must invoke its registered gate")
        runner_path = self.root / ".claude/skills/quality-engineering/scripts/qe_gate.py"
        if runner_path.is_file():
            runner_source = runner_path.read_text(encoding="utf-8")
            registered = set(re.findall(r'@_register\(["\']([^"\']+)["\']\)', runner_source))
            missing_runners = required_gate_ids - registered
            if missing_runners:
                self.error(".claude/skills/quality-engineering/scripts/qe_gate.py", f"required gate runners are not registered: {sorted(missing_runners)}")
        else:
            self.error(".claude/skills/quality-engineering/scripts/qe_gate.py", "QE gate runner is missing")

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

    def check_observation_boundary(self) -> None:
        relative = "config/observation_boundary.json"
        config = self.read_json(relative)
        if config is None:
            return
        if config.get("enabled") is not True:
            self.error(relative, "documentary enabled flag must remain true")
        if config.get("max_read_lines") != 80:
            self.error(relative, "max_read_lines must remain exactly 80")
        route = config.get("github_only_route")
        if not isinstance(route, dict):
            self.error(relative, "github_only_route object is required")
        else:
            if route.get("enabled") is not True or route.get("unknown_tool_policy") != "deny":
                self.error(relative, "GitHub-only route must be enabled with unknown-tool deny")
            if route.get("repository") != "StringsWebVortex/Trade-Bot":
                self.error(relative, "GitHub-only route repository must match StringsWebVortex/Trade-Bot")
        allowed_branch_bases = config.get("allowed_branch_bases")
        allowed_pr_bases = config.get("allowed_pull_request_bases")
        stack_base = "claude/project-thread-96rsrm"
        if not isinstance(allowed_branch_bases, list) or not all(isinstance(item, str) for item in allowed_branch_bases) or set(allowed_branch_bases) != {"main", stack_base, "codex/agent-scaffold-e2e-hardening", "codex/agent-scaffold-verified-repair"}:
            self.error(relative, "branch creation must permit main, the PR559 stack base, and approved scaffold stack branches")
        if not isinstance(allowed_pr_bases, list) or not all(isinstance(item, str) for item in allowed_pr_bases) or set(allowed_pr_bases) != {"main", stack_base, "codex/agent-scaffold-e2e-hardening"}:
            self.error(relative, "PR creation must permit main, the PR559 stack base, and the PR565 hardening branch")
        raw_protected = config.get("protected_boundary_paths")
        if not isinstance(raw_protected, list) or not all(isinstance(item, str) for item in raw_protected):
            self.error(relative, "protected_boundary_paths must be a list of strings")
            return
        protected = set(raw_protected)
        for path in (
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
        ):
            if path not in protected:
                self.error(relative, f"protected control-plane path is missing: {path}")

        hook_path = self.root / ".claude/hooks/pre_tool_use.py"
        if hook_path.is_file():
            source = hook_path.read_text(encoding="utf-8")
            for symbol in ("_read_boundary_violation", "_protected_boundary_violation", "_github_route_violation", "_local_check_violation"):
                if f"def {symbol}" not in source:
                    self.error(".claude/hooks/pre_tool_use.py", f"required enforcement function is missing: {symbol}")
        observation_path = self.root / ".claude/hooks/observation_gate.py"
        if observation_path.is_file():
            source = observation_path.read_text(encoding="utf-8")
            for token in ("def _git_diff_for_path", "diff-first", "observation withheld"):
                if token not in source:
                    self.error(".claude/hooks/observation_gate.py", f"required observation contract is missing: {token}")

    def check_command_policy(self) -> None:
        relative = "config/command_policy.json"
        config = self.read_json(relative)
        if config is None:
            return
        local_checks = config.get("local_checks")
        if not isinstance(local_checks, dict) or local_checks.get("enabled") is not False:
            self.error(relative, "agent-local checks must remain disabled; GitHub Actions is the execution path")
        ci_access = config.get("ci_log_access")
        if not isinstance(ci_access, dict) or ci_access.get("enabled") is not True:
            self.error(relative, "CI diagnostic access policy must remain enabled")
            return
        raw_denied = ci_access.get("denied_tool_patterns")
        if not isinstance(raw_denied, list) or not all(isinstance(item, str) for item in raw_denied):
            self.error(relative, "denied_tool_patterns must be a list of strings")
            return
        denied = set(raw_denied)
        required_denials = {
            "mcp__*__*job*log*",
            "mcp__*__*workflow*log*",
            "mcp__*__*workflow*artifact*",
            "mcp__*__*check*run*",
        }
        missing = required_denials - denied
        if missing:
            self.error(relative, f"CI diagnostic tool denials are incomplete: {sorted(missing)}")

    def check_codebase_index(self) -> None:
        index_path = self.root / "audit/codebase_index.md"
        script_path = self.root / "scripts/index.sh"
        if not index_path.is_file() or not script_path.is_file():
            self.error("audit/codebase_index.md", "generated codebase index or generator is missing")
            return
        index = index_path.read_text(encoding="utf-8")
        script = script_path.read_text(encoding="utf-8")
        required = (
            "## Agent Scaffold and Control Plane",
            "StringsWebVortex/Trade-Bot",
            ".claude/settings.json",
            ".claude/hooks/pre_tool_use.py",
            "scripts/claude/validate_scaffold.py",
            "tests/claude/",
        )
        for item in required:
            if item not in index:
                self.error("audit/codebase_index.md", f"current scaffold index is missing {item!r}")
        stale = (
            "Documented pre-existing failures (CLAUDE.md)",
            "pre_tool_use.py and _gh_contract.py missing",
        )
        for item in stale:
            if item in index or item in script:
                self.error("audit/codebase_index.md", f"stale scaffold claim remains: {item}")
        if "## Agent Scaffold and Control Plane" not in script:
            self.error("scripts/index.sh", "index generator omits the active agent scaffold map")

    def check_codeowners(self) -> None:
        root_path = self.root / "CODEOWNERS"
        effective_path = self.root / ".github" / "CODEOWNERS"
        if not root_path.is_file() or not effective_path.is_file():
            self.error("CODEOWNERS", "root and effective .github/CODEOWNERS files are required")
            return
        root_text = root_path.read_text(encoding="utf-8")
        effective_text = effective_path.read_text(encoding="utf-8")
        if root_text != effective_text:
            self.error(".github/CODEOWNERS", "effective GitHub CODEOWNERS must exactly mirror the root scaffold policy")
        rules: dict[str, list[str]] = {}
        for number, line in enumerate(effective_text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            fields = stripped.split()
            if len(fields) < 2:
                self.error(f".github/CODEOWNERS:{number}", "owner rule must contain a path and at least one owner")
                continue
            pattern, owners = fields[0], fields[1:]
            if pattern == "*":
                self.error(f".github/CODEOWNERS:{number}", "global wildcard ownership conflicts with the selective scaffold policy")
            if pattern in rules:
                self.error(f".github/CODEOWNERS:{number}", f"duplicate owner rule: {pattern}")
            if not all(owner.startswith("@") for owner in owners):
                self.error(f".github/CODEOWNERS:{number}", "every owner must be an explicit GitHub account or team")
            rules[pattern] = owners
        for pattern in sorted(REQUIRED_CODEOWNER_PATTERNS):
            if pattern not in rules:
                self.error(".github/CODEOWNERS", f"required control-plane owner rule is missing: {pattern}")

    def check_ci_workflow(self) -> None:
        relative = ".github/workflows/ci.yml"
        path = self.root / relative
        if not path.is_file():
            self.error(relative, "repository CI workflow is required")
            return
        source = path.read_text(encoding="utf-8")
        for token in (
            "merge_group:", "pull_request:", "python-lint:", "python-tests:",
            "python-coverage-floors:", "architecture:", "frontend:",
            "CI gate (all jobs green)", "ruff check .", "coverage report -m",
            "npm test", "npm run test:browser", "npm run build", "qe_gate.py --json",
        ):
            if token not in source:
                self.error(relative, f"repository quality-gate contract is missing: {token}")

    def validate(self) -> list[str]:
        self.check_required_files()
        self.check_settings()
        self.check_agents()
        self.check_skill()
        self.check_qe_config()
        self.check_command_policy()
        self.check_codebase_index()
        self.check_observation_boundary()
        self.check_codeowners()
        self.check_ci_workflow()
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
