"""Fail-closed PreToolUse boundary for repository-scoped agent operations."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HOOKS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(HOOKS_DIR))
sys.path.insert(0, str(ROOT))

import _gh_contract as ghc  # noqa: E402

REPOSITORY = "zulqarnain106612-cpu/Trade-Bot"
OWNER, REPO_NAME = REPOSITORY.split("/", 1)
CI_URL_RE = re.compile(
    r"(?:api\.github\.com|github\.com/)[^#\s]*(?:/actions/|/check-runs?|/check-suites?|/statuses/|/artifacts|/workflow_runs)",
    re.IGNORECASE,
)
PR_COMMENT_RE = re.compile(r"/(?:issues|pulls)/\d+/(?:comments|reviews)", re.IGNORECASE)
PATCH_HEADER_RE = re.compile(
    r"^python3 scripts/apply_ci_patch\.py --pr [1-9][0-9]* --head-sha [0-9a-f]{40} --patch-stdin <<'TB_CI_PATCH'$"
)

PROTECTED_BOUNDARY_PATHS: frozenset[str] = frozenset(
    {
        ".claude",
        ".claude/settings.json",
        ".claude/settings.local.json",
        ".claude/hooks",
        ".github/workflows",
        ".github/CODEOWNERS",
        ".mcp.json",
        "CLAUDE.md",
        "config/observation_boundary.json",
        "config/command_policy.json",
        "config/quality_registry.json",
        "common/command_schema.py",
        "common/shell_exec.py",
        "scripts/ci_diagnostics.py",
        "scripts/prfail",
        "scripts/apply_ci_patch.py",
        "scripts/ci_verdict.py",
        "scripts/local_checks.py",
        "tests/test_observation_boundary_contract.py",
        "tests/test_pre_tool_use_hook.py",
        "tests/test_github_route_contract.py",
        "src/agent_control",
        "src/agent_control/reliability.py",
        "src/agent_control/completion.py",
    }
)

def _normal_tool_name(name: str) -> tuple[str, str]:
    lowered = name.lower()
    if lowered.startswith("mcp__github__"):
        return "github", lowered.removeprefix("mcp__github__")
    if lowered.startswith("mcp__"):
        return "other-mcp", lowered
    return "native", name

def _repo_matches(data: dict[str, Any]) -> bool:
    full = data.get("repository_full_name") or data.get("repository_name")
    if isinstance(full, str) and full.lower() == REPOSITORY.lower():
        return True
    owner, repo = data.get("owner"), data.get("repo")
    return isinstance(owner, str) and isinstance(repo, str) and f"{owner}/{repo}".lower() == REPOSITORY.lower()

def _path_is_protected(value: str) -> bool:
    normalized = value.replace("\\", "/").strip("/")
    if not normalized:
        return False
    return any(normalized == item or normalized.startswith(item.rstrip("/") + "/") for item in PROTECTED_BOUNDARY_PATHS)

def _protected_boundary_violation(event: dict) -> str:
    name = str(event.get("tool_name", ""))
    data = event.get("tool_input") or {}
    candidates = [data.get("file_path"), data.get("path")]
    if name == "Bash":
        command = str(data.get("command", ""))
        candidates.extend(re.findall(r"(?:>|>>|tee\s+)(?:\s*)([./A-Za-z0-9_-][A-Za-z0-9_./-]*)", command))
        candidates.extend(re.findall(r"diff --git a/(\S+) b/", command))
    for candidate in candidates:
        if isinstance(candidate, str) and _path_is_protected(candidate):
            return f"Protected observation-boundary path cannot be mutated: {candidate}"
    return ""

def _read_boundary_violation(event: dict, config: dict) -> str:
    if event.get("tool_name") != "Read":
        return ""
    data = event.get("tool_input") or {}
    limit = data.get("limit")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        return "Read must specify a positive line limit no greater than 80"
    maximum = config.get("max_read_lines", 80)
    if not isinstance(maximum, int) or maximum > 80:
        maximum = 80
    if limit > maximum:
        return f"Read limit {limit} exceeds the hard 80-line observation boundary"
    return ""

def _local_check_violation(command: str, policy: dict) -> str:
    if not isinstance(command, str):
        return "Local command execution is disabled; use the GitHub MCP route."
    if command.strip() == "git status --short":
        return ""
    patterns = (
        r"\bpytest\b", r"\bpython(?:3)?\s+-m\s+(?:pytest|unittest|build)\b",
        r"\bpython(?:3)?\s+tests/", r"\b(?:ruff|mypy|pyright|bandit)\b",
        r"\bnpm\s+run\s+(?:test|build|typecheck)\b", r"\bcargo\s+(?:test|fmt)\b",
        r"\bmake\s+test\b", r"\bdocker\s+compose\s+build\b",
        r"\buv\s+run\s+pytest\b", r"\bscripts/(?:local_checks|problems)\b",
        r"\bqe_gate\.py\b", r"\bgit\s+diff\s+--check\b",
    )
    if any(re.search(pattern, command) for pattern in patterns):
        return "Local checks are disabled; CI is the authoritative verification route."
    return ""

def _valid_patch_command(command: str) -> tuple[bool, str]:
    lines = command.splitlines()
    if not lines or not PATCH_HEADER_RE.fullmatch(lines[0]):
        return False, "Only the exact report-bound patch command is permitted."
    if lines[-1:] != ["TB_CI_PATCH"]:
        return False, "Patch heredoc must have one final TB_CI_PATCH terminator."
    if any(line == "TB_CI_PATCH" for line in lines[1:-1]):
        return False, "Patch heredoc contains an early terminator."
    if not any(line.startswith("diff --git a/") for line in lines[1:-1]):
        return False, "Patch must contain a unified Git diff."
    for line in lines:
        match = re.match(r"diff --git a/(\S+) b/(\S+)", line)
        if match and (_path_is_protected(match.group(1)) or _path_is_protected(match.group(2))):
            return False, f"Protected observation-boundary path in patch: {match.group(1)}"
    return True, ""

def _github_route_violation(event: dict) -> str:
    tool_name = str(event.get("tool_name", ""))
    data = event.get("tool_input") or {}
    namespace, base_tool = _normal_tool_name(tool_name)

    if tool_name == "Bash":
        command = data.get("command", "")
        if isinstance(command, str) and re.fullmatch(r"\./scripts/prfail --pr [1-9][0-9]*", command):
            return ""
        if isinstance(command, str) and command.startswith("python3 scripts/apply_ci_patch.py"):
            ok, reason = _valid_patch_command(command)
            return "" if ok else reason
        return "GitHub-only boundary: Bash is denied; use GitHub MCP or ./scripts/prfail --pr <PR_NUMBER>."

    if namespace != "github":
        return "GitHub-only boundary: native and non-GitHub MCP tools are denied; use the contracted GitHub MCP route."

    if base_tool in ghc.DENIED_TOOLS:
        return ghc.DENIED_TOOLS[base_tool]
    if base_tool not in ghc.CONTRACTS:
        return f"Unverified GitHub MCP tool '{base_tool}' is denied."

    if base_tool in {"get_workflow_run_logs", "list_workflow_run_artifacts", "get_check_run", "get_job_logs", "actions_list", "actions_get"}:
        return f"CI logs, jobs, artifacts, and checks are denied through GitHub MCP tool '{base_tool}'."
    if base_tool in {"pull_request_read", "issue_read"}:
        method = str(data.get("method", ""))
        if method in {"get_status", "get_check_runs", "list_check_runs"}:
            return f"CI check access via method='{method}' is denied."
        if method in {"get_comments", "get_reviews", "get_review_comments"}:
            return "Arbitrary PR-comment and review bodies are denied."
        if method in {"get_diff", "get_files", "get_commits"}:
            return f"Whole-PR report method '{method}' is denied."
        if method not in {"get", "get_file_contents"}:
            return f"Unverified pull-request read method '{method}' is denied."

    if base_tool in {"get_file_contents", "search_code", "pull_request_read", "issue_read"}:
        if not _repo_matches(data):
            return f"GitHub MCP requests must explicitly identify only {REPOSITORY}."
        for value in data.values():
            if isinstance(value, str) and CI_URL_RE.search(value):
                return "CI data URLs are denied, including when carried by an otherwise allowed GitHub MCP request."
            if isinstance(value, str) and PR_COMMENT_RE.search(value):
                return "Arbitrary PR-comment reads are denied."
        if base_tool == "search_code":
            query = str(data.get("query", ""))
            if not query.strip():
                return f"Search must explicitly identify {REPOSITORY}."
            if re.search(r"\brepo:\s*[^ ]+", query, re.IGNORECASE):
                return f"Search cannot smuggle a second repository; scope it to {REPOSITORY}."

    if base_tool == "create_branch":
        if not _repo_matches(data):
            return f"Branch creation is restricted to {REPOSITORY}."
        branch = data.get("branch") or data.get("branch_name")
        source = data.get("from_branch") or data.get("base_ref")
        if not isinstance(branch, str) or not branch.strip() or branch in {"main", "master"}:
            return "A non-empty feature branch name is required."
        if source != "main" or data.get("sha"):
            return "Feature branches must be created from main; arbitrary refs and SHAs are denied."

    if base_tool == "create_pull_request":
        if not _repo_matches(data):
            return f"Pull requests are restricted to {REPOSITORY}."
        if (data.get("base") or data.get("base_branch")) != "main":
            return "Every pull request must target main."

    if base_tool in {"create_or_update_file"}:
        if not _repo_matches(data):
            return f"File writes are restricted to {REPOSITORY}."
        branch = data.get("branch")
        if not isinstance(branch, str) or not branch.strip() or branch in {"main", "master"}:
            return "File writes require an explicitly named feature branch; main and master are denied."
        path = data.get("path", "")
        if isinstance(path, str) and _path_is_protected(path):
            return f"Protected observation-boundary path cannot be changed: {path}"
        if data.get("sha"):
            store = ghc.BlobStore(ROOT / ".claude" / ".hook-state" / "gh_blobs")
            if store.get(str(path), branch) is None:
                return f"SHA for '{path}' was not fetched on branch '{branch}'; fetch it first."

    return ""

def _violations(event: dict, policy: dict) -> list[str]:
    violations = []
    read_problem = _read_boundary_violation(event, policy)
    protected_problem = _protected_boundary_violation(event)
    route_problem = _github_route_violation(event)
    for item in (read_problem, protected_problem, route_problem):
        if item:
            violations.append(item)
    return violations

def _enforcement(policy: dict) -> str:
    return str(policy.get("enforcement", "block"))

def _decision(payload: dict) -> dict:
    event = {"tool_name": payload.get("tool_name", ""), "tool_input": payload.get("tool_input") or {}}
    config_path = ROOT / "config" / "observation_boundary.json"
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        config = {}
    violations = _violations(event, config)
    if violations:
        return {"permissionDecision": "deny", "permissionDecisionReason": "; ".join(violations)}
    namespace, base_tool = _normal_tool_name(str(event.get("tool_name", "")))
    if namespace == "github" and base_tool == "get_file_contents":
        data = event.get("tool_input") or {}
        targets = [key for key in data if key in {"tb_lines", "tb_anchor"}]
        if len(targets) != 1:
            return {
                "permissionDecision": "deny",
                "permissionDecisionReason": "Read must name its target exactly once (add tb_lines or tb_anchor).",
            }
    return {"permissionDecision": "allow"}

def main() -> None:
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            raise ValueError("hook payload must be an object")
        decision = _decision(payload)
    except Exception as exc:
        decision = {
            "permissionDecision": "deny",
            "permissionDecisionReason": f"GitHub-only boundary failed closed: {type(exc).__name__}: {exc}",
        }
    print(json.dumps({"hookSpecificOutput": decision}))

if __name__ == "__main__":
    main()
