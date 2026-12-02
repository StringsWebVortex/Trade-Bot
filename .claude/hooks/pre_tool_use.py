"""Fail-closed GitHub-only PreToolUse and observation-boundary policy."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR", Path(__file__).resolve().parents[2])).resolve()
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / ".claude" / "hooks"))

_IMPORT_ERROR = ""
try:
    if not (ROOT / "common" / "command_schema.py").is_file():
        raise ImportError("repository command schema is missing")
    if not (ROOT / ".claude" / "hooks" / "_gh_contract.py").is_file():
        raise ImportError("GitHub route contract is missing")
    from common import command_schema as command_schema
    import _gh_contract as ghc
except Exception as exc:  # fail closed if any security contract cannot load
    _IMPORT_ERROR = f"security contract unavailable: {type(exc).__name__}: {exc}"
    try:
        import _gh_contract as ghc  # type: ignore[no-redef]
    except Exception:
        ghc = None  # type: ignore[assignment]
    command_schema = None  # type: ignore[assignment]

POLICY_PATH = ROOT / "config" / "command_policy.json"
BOUNDARY_PATH = ROOT / "config" / "observation_boundary.json"
CI_LOG_REFUSAL = (
    "THAPPAR — CI DIAGNOSTIC ACCESS BLOCKED. Use only: "
    "./scripts/prfail --pr <PR_NUMBER>. Direct or alternative diagnostic retrieval is prohibited."
)
_GITHUB_ONLY = (
    "GitHub-only boundary: native and uncontracted tools are denied. "
    "Use the scoped GitHub MCP route; CI diagnostics use only ./scripts/prfail --pr <PR_NUMBER>."
)
_CI_METHODS = frozenset({"get_status", "get_check_runs", "list_check_runs"})
_WHOLE_REPORT_METHODS = frozenset(
    {"get_diff", "get_files", "get_commits", "get_reviews", "get_review_comments", "get_comments"}
)
_SAFE_NATIVE_TOOLS = frozenset({"Task"})
_NATIVE_TOOLS = frozenset(
    {
        "Bash", "Read", "NotebookRead", "Glob", "Grep", "LS", "Write", "Edit",
        "MultiEdit", "NotebookEdit", "PowerShell", "Monitor", "WebFetch", "WebSearch",
    }
)
_CI_TOOL_RE = re.compile(
    r"(?:workflow.*(?:log|artifact|job|run|step)|(?:check|status).*(?:run|suite)|"
    r"get_commit_combined_status|fetch_workflow|list_workflow|get_job_logs)",
    re.IGNORECASE,
)
_REPO_EXPECTED = "StringsWebVortex/Trade-Bot"


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def _load_policy() -> dict[str, Any]:
    return _load_json(POLICY_PATH)


def _load_boundary() -> dict[str, Any]:
    return _load_json(BOUNDARY_PATH)


try:
    _BOUNDARY = _load_boundary()
    PROTECTED_BOUNDARY_PATHS: frozenset[str] = frozenset(
        str(p).replace("\\", "/").strip("/") for p in _BOUNDARY["protected_boundary_paths"]
    )
    _MAX_READ_LINES = min(80, int(_BOUNDARY.get("max_read_lines", 80)))
    if _MAX_READ_LINES < 1:
        raise ValueError("max_read_lines must be positive")
except Exception as exc:
    _BOUNDARY = {}
    PROTECTED_BOUNDARY_PATHS = frozenset()
    _MAX_READ_LINES = 80
    _IMPORT_ERROR = _IMPORT_ERROR or f"observation boundary unavailable: {type(exc).__name__}: {exc}"


def _normal_tool(tool_name: str) -> tuple[str, str]:
    """Return (namespace, base tool) with case-insensitive GitHub namespace."""
    lower = tool_name.lower()
    if lower.startswith("mcp__github__"):
        return "github", tool_name[len("mcp__github__"):]
    if lower.startswith("mcp__"):
        return "other-mcp", tool_name.split("__", 2)[-1]
    return "native", tool_name


def _repo_name(tool_input: dict[str, Any]) -> str:
    for key in ("repository_full_name", "repo_full_name", "repository_name"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().strip("/")
    owner = tool_input.get("owner")
    repo = tool_input.get("repo")
    if isinstance(owner, str) and isinstance(repo, str) and owner and repo:
        return f"{owner}/{repo}"
    return ""


def _repo_violation(tool_input: dict[str, Any]) -> str:
    repo = _repo_name(tool_input)
    if repo != _REPO_EXPECTED:
        return f"GitHub MCP repository must be explicitly scoped to {_REPO_EXPECTED}; got {repo or 'no repository'}."
    url = tool_input.get("url")
    if isinstance(url, str) and url.strip():
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError:
            return "GitHub MCP URL is malformed; an exact repository target is required."
        if parsed.scheme.lower() != "https" or parsed.username or parsed.password or port not in (None, 443):
            return "GitHub MCP URL must use HTTPS without credentials or a non-default port."
        host = (parsed.hostname or "").lower()
        parts = [part for part in parsed.path.split("/") if part]
        if host == "api.github.com":
            if len(parts) < 3 or parts[0] != "repos":
                return "GitHub API URL must identify /repos/{owner}/{repo}."
            from_url = f"{parts[1]}/{parts[2].removesuffix('.git')}"
        elif host in {"github.com", "www.github.com", "raw.githubusercontent.com"}:
            if len(parts) < 2:
                return "GitHub URL must identify an owner and repository."
            from_url = f"{parts[0]}/{parts[1].removesuffix('.git')}"
        else:
            return f"GitHub MCP URL host {host or 'unknown'} is outside the approved GitHub repository route."
        if from_url.lower() != _REPO_EXPECTED.lower():
            return f"GitHub MCP repository must be {_REPO_EXPECTED}; URL targets {from_url}."
    query = tool_input.get("query")
    if isinstance(query, str):
        for match in re.finditer(r"(?:^|\s)repo:([^\s]+)", query, re.IGNORECASE):
            if match.group(1).lower() != _REPO_EXPECTED.lower():
                return f"Search query conflicts with the required repository {_REPO_EXPECTED}."
    return ""

def _github_url_path(url: str) -> str:
    """Extract a file path only from recognized GitHub file-content URL forms."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ""
    parts = [unquote(part) for part in parsed.path.split("/") if part]
    host = (parsed.hostname or "").lower()
    if host == "api.github.com" and len(parts) >= 5 and parts[0] == "repos" and parts[3] == "contents":
        return "/".join(parts[4:])
    if host in {"github.com", "www.github.com"} and len(parts) >= 5 and parts[2] == "blob":
        return "/".join(parts[4:])
    if host == "raw.githubusercontent.com" and len(parts) >= 4:
        return "/".join(parts[3:])
    return ""


def _normal_path(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    path = value.replace("\\", "/").strip()
    return path[2:] if path.startswith("./") else path


def _is_protected_path(value: Any) -> bool:
    path = _normal_path(value)
    if not path:
        return False
    if path in PROTECTED_BOUNDARY_PATHS:
        return True
    if path == ".claude" or path.startswith(".claude/"):
        return True
    if path == ".github/workflows" or path.startswith(".github/workflows/"):
        return True
    protected_prefixes = (
        ".claude/", ".github/workflows/", "src/agent_control/", ".githooks/",
        "scripts/claude/", "docs/claude-scaffold/", "tests/claude/",
        "tests/agent_control/",
    )
    if any(path.startswith(prefix) for prefix in protected_prefixes):
        return True
    if path in {".claude", ".github/workflows", "src/agent_control", ".githooks", "scripts/claude", "docs/claude-scaffold", "tests/claude", "tests/agent_control"}:
        return True
    return any(path.startswith(p.rstrip("/") + "/") for p in PROTECTED_BOUNDARY_PATHS)


def _protected_boundary_violation(event: dict[str, Any]) -> str:
    tool_name = str(event.get("tool_name", ""))
    lower_name = tool_name.lower()
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return ""
    native_write = tool_name in {"Write", "Edit", "MultiEdit", "NotebookEdit"}
    github_write = lower_name.startswith("mcp__github__") and lower_name.split("__", 2)[-1] in {
        "create_or_update_file", "push_files", "delete_file", "update_file"
    }
    shell_route = tool_name == "Bash"
    if not (native_write or github_write or shell_route):
        return ""
    paths: list[str] = []
    for key in ("file_path", "path", "notebook_path", "filename"):
        if key in tool_input:
            paths.append(_normal_path(tool_input[key]))
    files = tool_input.get("files")
    if isinstance(files, list):
        paths.extend(_normal_path(item.get("path")) for item in files if isinstance(item, dict))
    if shell_route:
        command = tool_input.get("command", "")
        if isinstance(command, str) and re.search(r"(?:>|>>|\btee\b)", command):
            paths.extend(p for p in PROTECTED_BOUNDARY_PATHS if p in command)
            if ".claude/" in command or ".github/workflows" in command or "src/agent_control/" in command:
                paths.append(".claude")
    if any(_is_protected_path(path) for path in paths):
        return "Protected observation-boundary files and policy directories cannot be mutated through this route."
    return ""

def _read_boundary_violation(event: dict[str, Any], config: dict[str, Any] | None = None) -> str | None:
    if event.get("tool_name") != "Read":
        return ""
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return "Read denied by observation boundary; use the scoped GitHub MCP route and an explicit bounded line limit. CI diagnostics use only ./scripts/prfail --pr <PR_NUMBER>."
    limit = tool_input.get("limit")
    try:
        numeric_limit = int(limit)
    except (TypeError, ValueError):
        return f"Read denied by observation boundary; use GitHub MCP and an explicit limit of 1-{_MAX_READ_LINES} lines. CI diagnostics use only ./scripts/prfail --pr <PR_NUMBER>."
    if numeric_limit < 1 or numeric_limit > _MAX_READ_LINES:
        return f"Read denied by observation boundary; limit must be between 1 and {_MAX_READ_LINES} lines."
    return ""


def _local_check_violation(command: str, policy: dict[str, Any]) -> str:
    if not isinstance(command, str) or not command.strip():
        return ""
    local = policy.get("local_checks", {})
    if re.search(r"\bscripts/local_checks\.py\b", command):
        return "Local checks are disabled; GitHub Actions is the sole test/build/lint/quality execution path."
    patterns = local.get("blocked_patterns", []) if isinstance(local, dict) else []
    for pattern in patterns:
        try:
            if re.search(pattern, command, re.IGNORECASE):
                return "Local checks are disabled; GitHub Actions is the sole test/build/lint/quality execution path."
        except re.error:
            return "Local-check policy contains an invalid pattern; refusing the command."
    return ""


def _get_ci_verdict(hint: int | None = None) -> str:
    try:
        import ci_verdict  # type: ignore[import-not-found]
        if not ci_verdict.has_credentials():
            return CI_LOG_REFUSAL
        return str(ci_verdict.verdict(hint))
    except Exception as exc:
        return f"ci verdict unavailable: raw CI data remains denied ({type(exc).__name__})."


def _extract_pr_hint(tool_input: dict[str, Any]) -> int | None:
    for key in ("pullNumber", "pull_number", "pr_number"):
        value = tool_input.get(key)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    url = tool_input.get("url", "")
    if isinstance(url, str) and ghc is not None:
        return ghc._pr_number_from_url(url)
    return None


def _is_exact_prfail(command: str) -> bool:
    return bool(re.fullmatch(r"\s*\./scripts/prfail\s+--pr\s+[1-9][0-9]*\s*", command))


def _patch_command_violation(command: str) -> str:
    if command_schema is None or not command_schema.is_exact_patch_apply_command(command):
        return "GitHub-only boundary: shell commands are denied; use GitHub MCP or the exact PR report route."
    paths = re.findall(r"^diff --git a/(\S+) b/\S+$", command, re.MULTILINE)
    if not paths:
        return "Report-bound patch must contain at least one validated file section."
    for path in paths:
        if _is_protected_path(path):
            return f"Protected observation-boundary path {path!r} cannot be changed by the report-bound patch route."
    return ""


def _safe_repository_path(value: Any) -> str:
    """Accept only unambiguous POSIX repository-relative paths."""
    if not isinstance(value, str) or not value or value != value.strip() or "\\" in value:
        return ""
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        return ""
    if any(part in {"", ".", ".."} for part in value.split("/")):
        return ""
    return value


def _route_write(tool_input: dict[str, Any]) -> dict[str, Any]:
    repo_reason = _repo_violation(tool_input)
    if repo_reason:
        return {"permissionDecision": "deny", "permissionDecisionReason": repo_reason}
    branch = tool_input.get("branch")
    if not isinstance(branch, str) or not branch.strip():
        return {"permissionDecision": "deny", "permissionDecisionReason": "A named feature branch is required; 'branch' must be supplied."}
    if branch != branch.strip() or branch.startswith(("refs/", "origin/")) or branch in {"main", "master"}:
        return {"permissionDecision": "deny", "permissionDecisionReason": "Writes to main/master are denied; use a feature branch."}
    path = _safe_repository_path(tool_input.get("path"))
    if not path:
        return {"permissionDecision": "deny", "permissionDecisionReason": "Write path must be a safe repository-relative file path."}
    protected = _protected_boundary_violation({"tool_name": "mcp__github__create_or_update_file", "tool_input": {"path": path}})
    if protected:
        return {"permissionDecision": "deny", "permissionDecisionReason": protected}
    content = tool_input.get("content", "")
    if not isinstance(content, str):
        return {"permissionDecision": "deny", "permissionDecisionReason": "File content must be UTF-8 text."}
    store_dir = ROOT / ".claude" / ".hook-state" / "gh_blobs"
    store = ghc.BlobStore(store_dir)
    blob = store.get(path, branch)
    if tool_input.get("sha") and blob is None and not content.startswith(ghc.DELTA_SENTINEL):
        return {"permissionDecision": "deny", "permissionDecisionReason": f"sha was supplied for '{path}' but it was never fetched via get_file_contents — fetch it first."}
    if content.startswith(ghc.DELTA_SENTINEL):
        if blob is None:
            return {"permissionDecision": "deny", "permissionDecisionReason": f"delta patch requires a fetched body for '{path}' on '{branch}' — use get_file_contents first."}
        if tool_input.get("sha") not in (None, blob["sha"]):
            return {"permissionDecision": "deny", "permissionDecisionReason": f"supplied SHA does not match the fetched blob for '{path}' on '{branch}'."}
        result = ghc.apply_delta(blob["body"], content)
        if not result.ok:
            return {"permissionDecision": "deny", "permissionDecisionReason": result.reason}
        ok, reason = ghc.write_within_budget(blob["body"], result.content)
        if not ok:
            return {"permissionDecision": "deny", "permissionDecisionReason": reason}
        return {"permissionDecision": "allow", "updatedInput": {**tool_input, "content": result.content, "sha": blob["sha"]}}
    if blob is not None:
        if tool_input.get("sha") != blob["sha"]:
            return {"permissionDecision": "deny", "permissionDecisionReason": f"write SHA must exactly match the fetched blob SHA for '{path}' on '{branch}'."}
        ok, reason = ghc.write_within_budget(blob["body"], content)
        if not ok:
            return {"permissionDecision": "deny", "permissionDecisionReason": reason}
        if not tool_input.get("sha"):
            return {"permissionDecision": "deny", "permissionDecisionReason": "Fetched-file writes must include the fetched blob SHA."}
    return {"permissionDecision": "allow"}


def _allow() -> dict[str, str]:
    return {"permissionDecision": "allow"}


def _deny(reason: str) -> dict[str, str]:
    return {"permissionDecision": "deny", "permissionDecisionReason": reason}


def _enforcement(policy: dict[str, Any]) -> str:
    """Only repository-owned block/warn modes are recognized; environment overrides are ignored."""
    value = policy.get("enforcement", "block")
    return value if value in {"block", "warn"} else "block"


def _route_github_tool(base_tool: str, tool_input: dict[str, Any], *, strict: bool) -> dict[str, Any]:
    repo_reason = _repo_violation(tool_input)
    if base_tool == "search_code" and not _repo_name(tool_input):
        return {"permissionDecision": "deny", "permissionDecisionReason": "Search must explicitly identify the repository."}
    if base_tool not in {"get_me", "get_latest_release"} and repo_reason:
        return {"permissionDecision": "deny", "permissionDecisionReason": repo_reason}

    if base_tool == "get_file_contents":
        for value in tool_input.values():
            if isinstance(value, str) and ghc._is_ci_url(value):
                return {"permissionDecision": "deny", "permissionDecisionReason": _get_ci_verdict(_extract_pr_hint(tool_input))}
        url = tool_input.get("url", "")
        if isinstance(url, str) and re.search(r"/(?:issues/\d+/comments|pulls/\d+/(?:comments|reviews))", url, re.IGNORECASE):
            return {"permissionDecision": "deny", "permissionDecisionReason": "Arbitrary PR-comment bodies are denied; use the approved report route."}
        targets = [key for key in tool_input if key in {"tb_lines", "tb_anchor"}]
        if len(targets) > 1:
            return {"permissionDecision": "deny", "permissionDecisionReason": "Read must name its target exactly once."}
        if strict and not targets:
            return {"permissionDecision": "deny", "permissionDecisionReason": "Read must name its target (add tb_lines or tb_anchor)."}
        if targets:
            target = tool_input[targets[0]]
            if targets[0] == "tb_lines" and not re.fullmatch(r"[1-9][0-9]*(?:-[1-9][0-9]*)?", str(target)):
                return {"permissionDecision": "deny", "permissionDecisionReason": "tb_lines must be a positive line or bounded range."}
            if targets[0] == "tb_anchor" and (not isinstance(target, str) or not target.strip()):
                return {"permissionDecision": "deny", "permissionDecisionReason": "tb_anchor must be a non-empty unique anchor."}
        if strict:
            path = _safe_repository_path(tool_input.get("path"))
            ref = tool_input.get("ref") or tool_input.get("branch")
            if not path or not isinstance(ref, str) or not ref.strip():
                return {"permissionDecision": "deny", "permissionDecisionReason": "A safe repository-relative path and explicit ref are required for a bounded read."}
            url = tool_input.get("url")
            if isinstance(url, str) and url.strip() and _github_url_path(url) != path:
                return {"permissionDecision": "deny", "permissionDecisionReason": "GitHub file URL path must exactly match the bounded repository path."}
            try:
                target_store = ghc.ReadTargetStore(ROOT / ".claude" / ".hook-state" / "read_targets")
                target_store.put(path, ref, {targets[0]: tool_input[targets[0]]})
            except Exception as exc:
                return {"permissionDecision": "deny", "permissionDecisionReason": f"Read-target handoff failed closed ({type(exc).__name__})."}
        updated = {key: value for key, value in tool_input.items() if key not in {"tb_lines", "tb_anchor"}}
        return {"permissionDecision": "allow", "updatedInput": updated} if targets else {"permissionDecision": "allow"}

    if base_tool == "search_code":
        query = tool_input.get("query")
        if not isinstance(query, str) or not query.strip():
            return {"permissionDecision": "deny", "permissionDecisionReason": "Search must explicitly identify the repository and a non-empty query."}
        if not _repo_name(tool_input):
            return {"permissionDecision": "deny", "permissionDecisionReason": "Search must explicitly identify the repository."}
        return {"permissionDecision": "allow"}

    if base_tool in {"pull_request_read", "issue_read"}:
        method = str(tool_input.get("method", ""))
        if base_tool == "pull_request_read" and method in _CI_METHODS:
            verdict = _get_ci_verdict(_extract_pr_hint(tool_input))
            if verdict == CI_LOG_REFUSAL:
                verdict = f"{verdict} Requested method: {method}."
            return {"permissionDecision": "deny", "permissionDecisionReason": verdict}
        if method in _WHOLE_REPORT_METHODS:
            return {"permissionDecision": "deny", "permissionDecisionReason": f"GitHub MCP method '{method}' is denied by the repository observation boundary."}
        if method not in {"get", "get_pr_info", "get_issue"}:
            return {"permissionDecision": "deny", "permissionDecisionReason": f"GitHub MCP method '{method}' is denied by the repository observation boundary."}
        return {"permissionDecision": "allow"}

    if base_tool == "actions_run_trigger":
        workflow_value = tool_input.get("workflow_id") or tool_input.get("workflow_file") or ""
        workflow = str(workflow_value).strip()
        ref_value = tool_input.get("ref") or ""
        ref = str(ref_value).removeprefix("refs/heads/")
        allowed_ref = ref in {"main", "claude/project-thread-96rsrm"} or bool(
            re.fullmatch(r"codex/agent-scaffold-[a-z0-9-]+", ref)
        )
        if workflow not in {"ci.yml", "pyre.yml"} or not allowed_ref:
            return _deny(
                "Workflow dispatch is limited to ci.yml or pyre.yml on main, the active PR559 stack, or an agent-scaffold feature branch."
            )
        return _allow()

    if base_tool == "create_branch":
        branch = tool_input.get("branch") or tool_input.get("branch_name")
        from_branch = tool_input.get("from_branch") or tool_input.get("base_ref")
        allowed_bases = _BOUNDARY.get("allowed_branch_bases", [])
        if not isinstance(allowed_bases, list) or not isinstance(branch, str) or not branch.strip() or branch in {"main", "master"} or from_branch not in allowed_bases or tool_input.get("sha"):
            return {"permissionDecision": "deny", "permissionDecisionReason": "Branch creation requires a named feature branch based on an explicitly approved base ref."}
        return {"permissionDecision": "allow"}

    if base_tool == "create_pull_request":
        base = tool_input.get("base") or tool_input.get("base_branch")
        allowed_bases = _BOUNDARY.get("allowed_pull_request_bases", [])
        if not isinstance(allowed_bases, list) or base not in allowed_bases:
            return {"permissionDecision": "deny", "permissionDecisionReason": "New pull requests must target an explicitly approved base branch."}
        return {"permissionDecision": "allow"}

    if base_tool == "create_or_update_file":
        return _route_write(tool_input)

    if base_tool == "update_pull_request":
        requested_state = tool_input.get("state")
        if requested_state not in (None, "open"):
            return {"permissionDecision": "deny", "permissionDecisionReason": "The agent route may update an open PR but cannot close or otherwise change its state."}
        requested_base = tool_input.get("base") or tool_input.get("base_branch")
        allowed_bases = _BOUNDARY.get("allowed_pull_request_bases", [])
        if requested_base is not None and (not isinstance(allowed_bases, list) or requested_base not in allowed_bases):
            return {"permissionDecision": "deny", "permissionDecisionReason": "Pull requests must target an explicitly approved base branch."}

    return {"permissionDecision": "allow"}


def _route_ci_tool(base_tool: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    return {"permissionDecision": "deny", "permissionDecisionReason": _get_ci_verdict(_extract_pr_hint(tool_input))}


def _route_task(tool_input: dict[str, Any]) -> dict[str, Any]:
    agent = tool_input.get("subagent_type")
    prompt = tool_input.get("prompt")
    description = tool_input.get("description")
    if agent not in {
        "async-security-reviewer", "auditor", "context-gatherer", "debugger",
        "editor", "explorer", "fixer", "reviewer", "test-runner",
    }:
        return {"permissionDecision": "deny", "permissionDecisionReason": "Task may spawn only one of the nine contracted specialist agents."}
    if not isinstance(prompt, str) or not prompt.strip() or not isinstance(description, str) or not description.strip():
        return {"permissionDecision": "deny", "permissionDecisionReason": "Task requires a non-empty description and scoped prompt."}
    if tool_input.get("run_in_background") is True:
        return {"permissionDecision": "deny", "permissionDecisionReason": "Background agent runs are denied; use tracked foreground Task orchestration."}
    return {"permissionDecision": "allow"}


def _route_bash(tool_input: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    command = tool_input.get("command", "")
    if not isinstance(command, str):
        return {"permissionDecision": "deny", "permissionDecisionReason": _GITHUB_ONLY}
    if _is_exact_prfail(command):
        return {"permissionDecision": "allow"}
    if command_schema is not None and command_schema.is_exact_patch_apply_command(command):
        reason = _patch_command_violation(command)
        return {"permissionDecision": "deny", "permissionDecisionReason": reason} if reason else {"permissionDecision": "allow"}
    if (command_schema is not None and command_schema.is_ci_log_access(command)) or re.search(r"\btail\s+-[a-zA-Z]*f\b", command):
        return {"permissionDecision": "deny", "permissionDecisionReason": _get_ci_verdict()}
    local_reason = _local_check_violation(command, policy)
    if local_reason:
        return {"permissionDecision": "deny", "permissionDecisionReason": local_reason}
    return {"permissionDecision": "deny", "permissionDecisionReason": _GITHUB_ONLY}


def _github_route_violation(event: dict[str, Any]) -> str:
    tool_name = str(event.get("tool_name", ""))
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return _GITHUB_ONLY
    if _IMPORT_ERROR:
        return _IMPORT_ERROR
    read_reason = _read_boundary_violation(event)
    if read_reason:
        return read_reason
    namespace, base_tool = _normal_tool(tool_name)
    if namespace == "native":
        if tool_name in _SAFE_NATIVE_TOOLS:
            decision = _route_task(tool_input)
            return "" if decision["permissionDecision"] == "allow" else decision["permissionDecisionReason"]
        if tool_name == "Bash":
            protected = _protected_boundary_violation(event)
            if protected:
                return protected
            policy = _load_policy()
            decision = _route_bash(tool_input, policy)
            if decision["permissionDecision"] == "allow":
                return ""
            reason = decision["permissionDecisionReason"]
            return reason if "denied" in reason.lower() else f"{reason} (denied by GitHub-only boundary)."
        return _GITHUB_ONLY
    if namespace != "github":
        return _GITHUB_ONLY
    if ghc is None:
        return "GitHub MCP route contract unavailable; request denied."
    if base_tool not in ghc.VERIFIED_SERVER_TOOLS:
        return f"GitHub-only boundary: unverified GitHub MCP tool '{base_tool}' is denied."
    if base_tool in ghc.DENIED_TOOLS:
        return ghc.DENIED_TOOLS[base_tool]
    if _CI_TOOL_RE.search(base_tool) or base_tool in {"get_workflow_run_logs", "list_workflow_run_artifacts"}:
        return _get_ci_verdict(_extract_pr_hint(tool_input))
    if base_tool == "create_or_update_file":
        protected = _protected_boundary_violation(event)
        if protected:
            return protected
    decision = _route_github_tool(base_tool, tool_input, strict=True)
    return "" if decision["permissionDecision"] == "allow" else decision["permissionDecisionReason"]


def _violations(event: dict[str, Any], policy: dict[str, Any]) -> list[str]:
    violations: list[str] = []
    read_reason = _read_boundary_violation(event)
    if read_reason:
        violations.append(read_reason)
    tool_name = str(event.get("tool_name", ""))
    namespace, base_tool = _normal_tool(tool_name)
    if tool_name == "Bash" or (namespace == "github" and base_tool == "create_or_update_file"):
        protected = _protected_boundary_violation(event)
        if protected:
            violations.append(protected)
    if event.get("tool_name") == "Bash":
        command = (event.get("tool_input") or {}).get("command", "")
        local_reason = _local_check_violation(command, policy)
        if local_reason:
            violations.append(local_reason)
    route = _github_route_violation(event)
    if route:
        violations.append(route)
    return violations


def main() -> None:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("hook payload must be a JSON object")
        tool_name = payload.get("tool_name", "")
        tool_input = payload.get("tool_input", {})
        if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
            raise ValueError("hook payload requires tool_name and object tool_input")
        if _IMPORT_ERROR:
            decision = {"permissionDecision": "deny", "permissionDecisionReason": _IMPORT_ERROR}
        else:
            policy = _load_policy()
            event = {"tool_name": tool_name, "tool_input": tool_input}
            namespace, base_tool = _normal_tool(tool_name)
            protected = (
                _protected_boundary_violation(event)
                if tool_name == "Bash" or (namespace == "github" and base_tool == "create_or_update_file")
                else ""
            )
            read_reason = _read_boundary_violation(event)
            if protected or read_reason:
                decision = {"permissionDecision": "deny", "permissionDecisionReason": protected or read_reason}
            else:
                if namespace == "native" and tool_name in _SAFE_NATIVE_TOOLS:
                    decision = _route_task(tool_input)
                elif namespace == "native" and tool_name == "Bash":
                    decision = _route_bash(tool_input, policy)
                elif namespace != "github":
                    decision = {"permissionDecision": "deny", "permissionDecisionReason": _GITHUB_ONLY}
                elif ghc is None or base_tool not in ghc.VERIFIED_SERVER_TOOLS:
                    decision = {"permissionDecision": "deny", "permissionDecisionReason": f"GitHub-only boundary: unverified GitHub MCP tool '{base_tool}' is denied."}
                elif base_tool in ghc.DENIED_TOOLS:
                    decision = {"permissionDecision": "deny", "permissionDecisionReason": ghc.DENIED_TOOLS[base_tool]}
                elif _CI_TOOL_RE.search(base_tool) or base_tool in {"get_workflow_run_logs", "list_workflow_run_artifacts"}:
                    decision = _route_ci_tool(base_tool, tool_input)
                else:
                    decision = _route_github_tool(base_tool, tool_input, strict=True)
        sys.stdout.write(json.dumps({"hookSpecificOutput": decision}) + "\n")
    except Exception as exc:
        reason = f"PreToolUse boundary failed closed: {type(exc).__name__}: {exc}"
        sys.stdout.write(json.dumps({"hookSpecificOutput": {"permissionDecision": "deny", "permissionDecisionReason": reason}}) + "\n")
    raise SystemExit(0)


if __name__ == "__main__":
    main()
