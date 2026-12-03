"""Fail-closed PreToolUse route, policy, and write-budget enforcement."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2]).resolve()
_HOOKS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_HOOKS_DIR))
sys.path.insert(0, str(ROOT))

import _gh_contract as ghc  # noqa: E402

try:
    from common.command_schema import (  # noqa: E402
        CI_COMMENT_ALLOW_PATTERNS,
        CI_LOG_REFUSAL,
        LOCAL_CHECK_REFUSAL,
        is_ci_log_access,
        is_local_check_execution,
    )

    COMMAND_SCHEMA_AVAILABLE = True
    COMMAND_SCHEMA_ERROR = ""
except Exception as exc:  # fail closed if the shared policy implementation is unavailable
    COMMAND_SCHEMA_AVAILABLE = False
    COMMAND_SCHEMA_ERROR = f"{type(exc).__name__}: {exc}"
    CI_COMMENT_ALLOW_PATTERNS = ()
    CI_LOG_REFUSAL = "CI diagnostic access is blocked; use ./scripts/prfail --pr <PR_NUMBER>."
    LOCAL_CHECK_REFUSAL = "Local checks are disabled; GitHub Actions is the sole execution path."

    def is_ci_log_access(_command: str) -> bool:
        return True

    def is_local_check_execution(_command: str) -> bool:
        return True


REPOSITORY = "StringsWebVortex/Trade-Bot"
_TAIL_LOG_RE = re.compile(r"\btail\s+-[a-zA-Z]*f\b")
_MAX_SEARCH_ITEMS = 40
_CI_TOOL_METHODS = frozenset({"get_status", "get_check_runs", "list_check_runs"})
_ALWAYS_CI_TOOLS = frozenset({"get_workflow_run_logs", "list_workflow_run_artifacts"})
_PR_COMMENT_RE = re.compile(r"/(?:issues|pulls?)/\d+/(?:comments|reviews)", re.IGNORECASE)

PROTECTED_BOUNDARY_PATHS: frozenset[str] = frozenset(
    {
        ".claude",
        ".claude/settings.json",
        ".claude/settings.local.json",
        ".claude/hooks",
        ".claude/skills/quality-engineering",
        ".github/workflows",
        ".github/CODEOWNERS",
        "CODEOWNERS",
        ".mcp.json",
        "CLAUDE.md",
        "config/command_policy.json",
        "config/command_policy.schema.json",
        "config/observation_boundary.json",
        "config/observation_boundary.schema.json",
        "common/command_schema.py",
        "common/shell_exec.py",
        "scripts/ci_diagnostics.py",
        "scripts/codex_setup.sh",
        "scripts/prfail",
        "scripts/apply_ci_patch.py",
        "scripts/ci_verdict.py",
        "scripts/local_checks.py",
        "tests/test_observation_boundary_contract.py",
        "tests/test_pre_tool_use_hook.py",
        "tests/test_github_route_contract.py",
        "src/agent_control",
        "src/quality",
        "src/agent_control/reliability.py",
        "src/agent_control/completion.py",
        "scripts/architecture",
        "scripts/arch_gate.sh",
        "scripts/claude",
        "scripts/claude/validate_scaffold.py",
        "config/arch_baseline.json",
        "tests/test_arch_ignore_scoping.py",
        "tests/test_arch_baseline_is_current.py",
        "tests/test_law12_cipher_suite_pattern.py",
        "tests/test_crypto_architect_skill.py",
        "config/quality_registry.json",
        "tests/claude/test_scaffold_validator.py",
        "tests/agent_control",
        "tests/quality",
        "tests/claude",
        "docs/quality",
        "CONTRIBUTING.md",
        "Dockerfile",
        "pyproject.toml",
        "requirements.txt",
        "requirements-dev.txt",
        "requirements-pyre.txt",
        "requirements-torch.txt",
        ".python-version",
        "config/quality_registry.d",
        "tests/test_ci_diagnostics.py",
        "tests/test_ci_log_access.py",
        "tests/test_local_checks.py",
        "tests/test_apply_ci_patch.py",
        "docs/quality/REQUIREMENTS_TRACEABILITY.md",
        "AGENTS.md",
        "tests/test_ci_failure_notify_workflow.py",
        "tests/test_ci_notice_supersession.py",
        "tests/test_merge_queue_wiring.py",
    }
)


def _load_json(relative: str) -> dict[str, Any]:
    try:
        value = json.loads((ROOT / relative).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _policy() -> dict[str, Any]:
    return _load_json("config/command_policy.json")


def _observation_policy() -> dict[str, Any]:
    return _load_json("config/observation_boundary.json")


def _repository_name() -> str:
    configured = (_policy().get("github_route") or {}).get("repository")
    return configured if isinstance(configured, str) and "/" in configured else REPOSITORY


def _repo_matches(data: dict[str, Any]) -> bool:
    expected = _repository_name().lower()
    references: list[str] = []
    for key in ("repository_full_name", "repository_name", "repo_full_name", "full_name"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            references.append(value.strip().lower())
    owner, repo = data.get("owner"), data.get("repo")
    if isinstance(owner, str) and isinstance(repo, str):
        references.append(f"{owner}/{repo}".lower())
    for value in data.values():
        if not isinstance(value, str) or "github.com/" not in value.lower():
            continue
        match = re.search(r"github\.com/(?:repos/)?([^/]+)/([^/#?]+)", value, re.IGNORECASE)
        if match:
            references.append(f"{match.group(1)}/{match.group(2)}".lower())
    return bool(references) and all(value == expected for value in references)


def _path_is_protected(value: str) -> bool:
    path = Path(value.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        return True
    normalized = "/".join(part for part in path.parts if part not in {"", "."})
    if not normalized:
        return True
    configured = _observation_policy().get("protected_boundary_paths", [])
    policy_paths = (
        {item for item in configured if isinstance(item, str) and item.strip()}
        if isinstance(configured, list)
        else set()
    )
    protected = set(PROTECTED_BOUNDARY_PATHS) | policy_paths
    return any(
        normalized == item or normalized.startswith(item.rstrip("/") + "/") for item in protected
    )


def _get_ci_verdict(hint: int | None = None) -> str:
    try:
        from scripts import ci_verdict

        if not ci_verdict.has_credentials():
            return ""
        return ci_verdict.verdict(hint=hint)
    except Exception as exc:
        return f"ci verdict unavailable: {exc}"


def _is_bash_ci_route(command: str) -> bool:
    return bool(is_ci_log_access(command) or _TAIL_LOG_RE.search(command))


def _extract_pr_hint(tool_input: dict) -> int | None:
    if "pullNumber" in tool_input:
        try:
            return int(tool_input["pullNumber"])
        except (TypeError, ValueError):
            return None
    url = tool_input.get("url", "")
    if isinstance(url, str) and url:
        number = ghc._pr_number_from_url(url)
        if number is not None:
            return number
    command = tool_input.get("command", "")
    if isinstance(command, str):
        match = re.search(r"(?:--pr|--pull-request)\\s+([1-9][0-9]*)", command)
        if match:
            return int(match.group(1))
    return None


def _route_ci_tool(base_tool: str, tool_input: dict) -> dict:
    hint = _extract_pr_hint(tool_input)
    verdict = _get_ci_verdict(hint=hint)
    if verdict:
        return {"permissionDecision": "deny", "permissionDecisionReason": verdict}
    method = tool_input.get("method", base_tool)
    return {
        "permissionDecision": "deny",
        "permissionDecisionReason": f"CI data access via '{method}' is blocked; use ./scripts/prfail --pr <PR_NUMBER>.",
    }


def _local_check_violation(command: str, policy: dict) -> str:
    if not COMMAND_SCHEMA_AVAILABLE:
        return "Local checks are disabled because the shared command policy could not be loaded."
    if command.strip() == "git status --short":
        return ""
    if is_local_check_execution(command):
        return LOCAL_CHECK_REFUSAL
    return ""


def _git_command_violation(tool_input: dict) -> str:
    command = str(tool_input.get("command", ""))
    if not re.search(r"(^|[;&|\s])git(?:\s|$)", command):
        return ""
    try:
        from agent_control.hooks import git_guard

        reason = git_guard({"cwd": str(ROOT), "tool_input": tool_input})
    except Exception:
        return "GitHub-only boundary: Git authorization guard failed closed."
    if reason:
        return f"GitHub-only boundary: {reason}"
    return "GitHub-only boundary: local Git commands are disabled; use the contracted GitHub MCP operations."


def _route_bash(tool_input: dict) -> dict:
    command = tool_input.get("command", "")
    if not isinstance(command, str):
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "GitHub-only boundary: invalid Bash command.",
        }
    if not COMMAND_SCHEMA_AVAILABLE:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"GitHub-only boundary: command policy unavailable ({COMMAND_SCHEMA_ERROR}); failing closed.",
        }
    if any(re.fullmatch(pattern, command) for pattern in CI_COMMENT_ALLOW_PATTERNS):
        return {"permissionDecision": "allow"}
    if _is_bash_ci_route(command):
        return _route_ci_tool("Bash CI diagnostics", {"command": command})
    git_problem = _git_command_violation(tool_input)
    if git_problem:
        return {"permissionDecision": "deny", "permissionDecisionReason": git_problem}
    local_problem = _local_check_violation(command, _policy())
    if local_problem or re.search(r"\bscripts/problems\b", command):
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": local_problem or LOCAL_CHECK_REFUSAL,
        }
    return {
        "permissionDecision": "deny",
        "permissionDecisionReason": "GitHub-only boundary: Bash is denied; use contracted GitHub MCP operations or ./scripts/prfail --pr <PR_NUMBER>.",
    }


def _route_pull_request_read(tool_input: dict) -> dict:
    method = str(tool_input.get("method", ""))
    if method in _CI_TOOL_METHODS:
        return _route_ci_tool("pull_request_read", tool_input)
    if method in {"get_comments", "get_reviews", "get_review_comments"}:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"PR comment/review method '{method}' is denied; arbitrary bodies are blocked.",
        }
    if method in {"get_diff", "get_files", "get_commits"}:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"Whole-PR report method '{method}' is denied.",
        }
    if method != "get":
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"Unverified pull-request read method '{method}' is denied.",
        }
    return {"permissionDecision": "allow"}


def _route_get_file_contents(tool_input: dict) -> dict:
    for value in tool_input.values():
        if isinstance(value, str) and ghc._is_ci_url(value):
            hint = ghc._pr_number_from_url(value)
            verdict = _get_ci_verdict(hint=hint)
            return {
                "permissionDecision": "deny",
                "permissionDecisionReason": verdict or "CI URL detected in read request.",
            }
        if isinstance(value, str) and _PR_COMMENT_RE.search(value):
            return {
                "permissionDecision": "deny",
                "permissionDecisionReason": "Arbitrary PR-comment reads are denied.",
            }

    tb_keys = {key for key in tool_input if key.startswith("tb_")}
    if len(tb_keys) > 1:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "read must name its target exactly once",
        }
    if not tb_keys:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "read must name its target (add tb_lines or tb_anchor)",
        }
    if not tb_keys.issubset({"tb_lines", "tb_anchor"}):
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "unrecognized bounded-read target",
        }
    target = {key: tool_input[key] for key in tb_keys}
    path = tool_input.get("path", "")
    branch = tool_input.get("ref") or tool_input.get("branch") or "main"
    if (
        not isinstance(path, str)
        or not path
        or len(path) > 1024
        or Path(path).is_absolute()
        or ".." in Path(path).parts
    ):
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "read path must be repository-relative and at most 1024 characters",
        }
    if not isinstance(branch, str) or not branch.strip() or len(branch) > 255:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "read ref must be a non-empty branch or commit reference",
        }
    # Persist the target before stripping private hook fields from the MCP call.
    try:
        target_store = ghc.ReadTargetStore(ROOT / ".claude" / ".hook-state" / "gh_targets")
        target_store.put(path, str(branch), target)
    except Exception as exc:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"bounded-read target could not be persisted: {exc}",
        }
    updated = {key: value for key, value in tool_input.items() if not key.startswith("tb_")}
    return {"permissionDecision": "allow", "updatedInput": updated}


def _route_write(tool_input: dict) -> dict:
    content = tool_input.get("content", "")
    path = tool_input.get("path", "")
    branch = tool_input.get("branch", "")
    if (
        not isinstance(path, str)
        or not path
        or Path(path).is_absolute()
        or ".." in Path(path).parts
    ):
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "write path must be repository-relative",
        }
    if not isinstance(branch, str) or not branch.strip() or branch in {"main", "master"}:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "file writes require an explicitly named feature branch (missing or invalid 'branch'); main and master are denied",
        }
    registry_entry_creation = (
        path.startswith("config/quality_registry.d/")
        and re.fullmatch(r"config/quality_registry\.d/[A-Z][A-Z0-9]*-[0-9]+\.json", path)
        and not tool_input.get("sha")
    )
    if _path_is_protected(path) and not registry_entry_creation:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"protected observation-boundary path cannot be changed: {path}",
        }
    if not isinstance(content, str):
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "file content must be a string",
        }
    if len(content.encode("utf-8")) > ghc.MAX_CACHED_BODY_BYTES:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"file content exceeds the {ghc.MAX_CACHED_BODY_BYTES}-byte write limit",
        }

    store = ghc.BlobStore(ROOT / ".claude" / ".hook-state" / "gh_blobs")
    blob = store.get(path, branch)
    supplied_sha = tool_input.get("sha")

    if blob is None:
        if supplied_sha:
            return {
                "permissionDecision": "deny",
                "permissionDecisionReason": f"sha was supplied for '{path}' but its base body and SHA were never fetched — use get_file_contents first.",
            }
        if content.startswith(ghc.DELTA_SENTINEL):
            return {
                "permissionDecision": "deny",
                "permissionDecisionReason": f"delta patch requires a fetched body and SHA for '{path}' on '{branch}' — use get_file_contents first.",
            }
        # No base SHA means this is a create-only request; GitHub rejects it if the path already exists.
        return {"permissionDecision": "allow"}

    base_sha = blob.get("sha")
    if not isinstance(base_sha, str) or not base_sha:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "fetched file body has no GitHub SHA; refusing an update",
        }
    if not isinstance(supplied_sha, str) or not supplied_sha:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "existing file updates require the exact SHA returned by the bounded GitHub read",
        }
    if supplied_sha != base_sha:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "stale file SHA; fetch the file again before writing",
        }

    if content.startswith(ghc.DELTA_SENTINEL):
        result = ghc.apply_delta(blob["body"], content)
        if not result.ok:
            return {"permissionDecision": "deny", "permissionDecisionReason": result.reason}
        ok, reason = ghc.write_within_budget(blob["body"], result.content)
        if not ok:
            return {"permissionDecision": "deny", "permissionDecisionReason": reason}
        return {
            "permissionDecision": "allow",
            "updatedInput": {**tool_input, "content": result.content, "sha": base_sha},
        }

    ok, reason = ghc.write_within_budget(blob["body"], content)
    if not ok:
        return {"permissionDecision": "deny", "permissionDecisionReason": reason}
    return {"permissionDecision": "allow"}


def _route_search_code(tool_input: dict) -> dict:
    query = tool_input.get("query", "")
    if not isinstance(query, str) or not query.strip():
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"Search must explicitly identify {_repository_name()}.",
        }
    if re.search(r"\brepo:\s*[^ ]+", query, re.IGNORECASE):
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"Search cannot smuggle a second repository; scope it to {_repository_name()}.",
        }
    if any(
        isinstance(value, str) and (_PR_COMMENT_RE.search(value) or ghc._is_ci_url(value))
        for value in tool_input.values()
    ):
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "CI data URLs and arbitrary PR-comment reads are denied.",
        }
    per_page = tool_input.get("perPage", tool_input.get("per_page", 30))
    if (
        isinstance(per_page, bool)
        or not isinstance(per_page, int)
        or not 1 <= per_page <= _MAX_SEARCH_ITEMS
    ):
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"GitHub code search is limited to {_MAX_SEARCH_ITEMS} results per request.",
        }
    return {"permissionDecision": "allow"}


def _route_create_branch(tool_input: dict) -> dict:
    branch = tool_input.get("branch") or tool_input.get("branch_name")
    source = tool_input.get("from_branch") or tool_input.get("base_ref")
    if not isinstance(branch, str) or not branch.strip() or branch in {"main", "master"}:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "a non-empty feature branch name is required",
        }
    if source != "main" or tool_input.get("sha"):
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "feature branches must be created from main; arbitrary refs and SHAs are denied",
        }
    return {"permissionDecision": "allow"}


def _route_create_pull_request(tool_input: dict) -> dict:
    if (tool_input.get("base") or tool_input.get("base_branch")) != "main":
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "every pull request must target main",
        }
    head = tool_input.get("head") or tool_input.get("head_branch")
    if not isinstance(head, str) or not head.strip() or head in {"main", "master"}:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "pull requests require a feature-branch head",
        }
    return {"permissionDecision": "allow"}


def _repo_violation(tool_input: dict) -> str:
    if not _repo_matches(tool_input):
        return f"GitHub MCP requests must explicitly identify only {_repository_name()}."
    return ""


def _github_route_violation(event: dict) -> str:
    tool_name = str(event.get("tool_name", ""))
    tool_input = event.get("tool_input") or {}
    if tool_name == "Bash":
        decision = _route_bash(tool_input)
        return (
            str(decision.get("permissionDecisionReason", ""))
            if decision.get("permissionDecision") == "deny"
            else ""
        )

    lowered = tool_name.lower()
    if not lowered.startswith("mcp__github__"):
        return "GitHub-only boundary: native and non-GitHub MCP tools are denied; use the contracted GitHub MCP route."
    base_tool = lowered.removeprefix("mcp__github__")
    if base_tool in ghc.DENIED_TOOLS:
        return ghc.DENIED_TOOLS[base_tool]
    if base_tool not in ghc.CONTRACTS:
        return f"GitHub-only boundary: unverified GitHub MCP tool '{base_tool}' is denied."

    if base_tool in _ALWAYS_CI_TOOLS:
        return str(
            _route_ci_tool(base_tool, tool_input).get(
                "permissionDecisionReason", "CI data access is denied."
            )
        )
    if base_tool in {
        "get_file_contents",
        "search_code",
        "pull_request_read",
        "create_or_update_file",
        "create_branch",
        "create_pull_request",
    }:
        repo_problem = _repo_violation(tool_input)
        if repo_problem:
            return repo_problem
    if base_tool == "get_file_contents":
        if any(isinstance(value, str) and ghc._is_ci_url(value) for value in tool_input.values()):
            return str(
                _route_get_file_contents(tool_input).get(
                    "permissionDecisionReason", "CI URL detected in read request."
                )
            )
        if any(
            isinstance(value, str) and _PR_COMMENT_RE.search(value) for value in tool_input.values()
        ):
            return "Arbitrary PR-comment reads are denied."
        if not any(key in tool_input for key in ("tb_lines", "tb_anchor")):
            return ""
    routes = {
        "get_file_contents": _route_get_file_contents,
        "search_code": _route_search_code,
        "pull_request_read": _route_pull_request_read,
        "create_or_update_file": _route_write,
        "create_branch": _route_create_branch,
        "create_pull_request": _route_create_pull_request,
    }
    route = routes.get(base_tool)
    if route is None:
        return f"GitHub MCP tool '{base_tool}' is contracted but not in the operational allowlist."
    decision = route(tool_input)
    if decision.get("permissionDecision") == "deny":
        return str(decision.get("permissionDecisionReason", "GitHub MCP route denied."))
    return ""


def _read_boundary_violation(event: dict, policy: dict) -> str:
    configured_tools = policy.get("native_read_tools", []) if isinstance(policy, dict) else []
    native_read_tools = {"Read"}
    if isinstance(configured_tools, list):
        native_read_tools.update(
            item for item in configured_tools if isinstance(item, str) and item.strip()
        )
    if event.get("tool_name") not in native_read_tools:
        return ""
    data = event.get("tool_input") or {}
    limit = data.get("limit")
    limits = policy.get("limits", {}) if isinstance(policy, dict) else {}
    source_maximum = limits.get("max_source_lines", 80) if isinstance(limits, dict) else 80
    read_maximum = policy.get("max_read_lines", 80) if isinstance(policy, dict) else 80
    valid_limits = [
        value
        for value in (source_maximum, read_maximum, 80)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1
    ]
    maximum = min(valid_limits) if valid_limits else 80
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        return f"Read must specify a positive line limit no greater than {maximum}."
    if limit > maximum:
        return f"Read limit {limit} exceeds the hard {maximum}-line observation boundary."
    return ""


def _protected_boundary_violation(event: dict) -> str:
    name = str(event.get("tool_name", ""))
    name = name.lower()
    if name not in {
        "write",
        "edit",
        "multiedit",
        "bash",
        "mcp__github__create_or_update_file",
        "mcp__github__update_file",
    }:
        return ""
    data = event.get("tool_input") or {}
    candidates = [data.get("file_path"), data.get("path")]
    if name == "bash":
        command = str(data.get("command", ""))
        candidates.extend(
            re.findall(r"(?:>|>>|tee\s+)\s*([./A-Za-z0-9_-][A-Za-z0-9_./-]*)", command)
        )
        candidates.extend(re.findall(r"diff --git a/(\S+) b/", command))
    for candidate in candidates:
        if not isinstance(candidate, str) or not _path_is_protected(candidate):
            continue
        additive_registry_entry = (
            name == "mcp__github__create_or_update_file"
            and candidate.startswith("config/quality_registry.d/")
            and re.fullmatch(r"config/quality_registry\.d/[A-Z][A-Z0-9]*-[0-9]+\.json", candidate)
            and not data.get("sha")
        )
        if not additive_registry_entry:
            return f"Protected observation-boundary path cannot be mutated: {candidate}"
    return ""


def _violations(event: dict, policy: dict) -> list[str]:
    problems = []
    read_problem = _read_boundary_violation(event, policy)
    protected_problem = _protected_boundary_violation(event)
    route_problem = _github_route_violation(event)
    for problem in (read_problem, protected_problem, route_problem):
        if problem:
            problems.append(problem)
    return problems


def _enforcement(policy: dict) -> str:
    """Only the repository policy determines enforcement; environment overrides cannot weaken it."""
    return str(policy.get("enforcement", "block"))


def _decision(payload: dict) -> dict:
    event = {
        "tool_name": payload.get("tool_name", ""),
        "tool_input": payload.get("tool_input") or {},
    }
    policy = _observation_policy()
    problems = _violations(event, policy)
    if problems:
        return {"permissionDecision": "deny", "permissionDecisionReason": "; ".join(problems)}

    name = str(event.get("tool_name", "")).lower()
    base_tool = name.removeprefix("mcp__github__")
    data = event.get("tool_input") or {}
    routes = {
        "get_file_contents": _route_get_file_contents,
        "search_code": _route_search_code,
        "pull_request_read": _route_pull_request_read,
        "create_or_update_file": _route_write,
        "create_branch": _route_create_branch,
        "create_pull_request": _route_create_pull_request,
    }
    if event.get("tool_name") == "Bash":
        return _route_bash(data)
    route = routes.get(base_tool)
    if route is None:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "GitHub-only boundary: tool is not operationally allowlisted.",
        }
    return route(data)


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            raise ValueError("hook payload must be a JSON object")
        decision = _decision(payload)
    except Exception as exc:
        decision = {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"GitHub-only boundary failed closed: {type(exc).__name__}: {exc}",
        }
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **decision}}))


if __name__ == "__main__":
    main()
