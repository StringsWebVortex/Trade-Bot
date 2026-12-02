"""GitHub route contract — tool inventory, delta patch, write budget, blob store."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DELTA_SENTINEL = "##CLAUDE-DELTA##"
HARD_MAX_DELTA_BLOCKS = 20
HARD_MAX_TARGET_LINES = 100

_SMALL_FILE_THRESHOLD = 10
_BULK_REWRITE_RATIO = 0.5


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass
class Result:
    ok: bool
    content: str = ""
    reason: str = ""


# ---------------------------------------------------------------------------
# Delta patch
# ---------------------------------------------------------------------------

_BLOCK_RE = re.compile(
    r"<<<<<<< OLD\n(.*?)\n======= NEW\n(.*?)\n>>>>>>> END\n",
    re.DOTALL,
)


def apply_delta(base: str, patch: str) -> Result:
    """Apply a DELTA_SENTINEL-prefixed patch to base text."""
    if not patch.startswith(DELTA_SENTINEL + "\n"):
        return Result(ok=False, reason="payload is not well-formed: missing sentinel")

    body = patch[len(DELTA_SENTINEL) + 1 :]
    blocks = _BLOCK_RE.findall(body)

    if not blocks and body.strip():
        return Result(ok=False, reason="payload is not well-formed: no recognizable blocks")

    if len(blocks) > HARD_MAX_DELTA_BLOCKS:
        return Result(
            ok=False,
            reason=(
                f"at most {HARD_MAX_DELTA_BLOCKS} delta blocks are allowed; "
                f"got {len(blocks)}"
            ),
        )

    result = base
    for old, new in blocks:
        old_with_nl = old + "\n"
        count = result.count(old_with_nl)
        if count == 0:
            return Result(ok=False, reason=f"anchor is not present in the file: {old!r}")
        if count > 1:
            return Result(ok=False, reason=f"anchor is ambiguous ({count} matches): {old!r}")
        result = result.replace(old_with_nl, new + "\n", 1)

    return Result(ok=True, content=result)


# ---------------------------------------------------------------------------
# Write budget
# ---------------------------------------------------------------------------


def write_within_budget(before: str, after: str) -> tuple[bool, str]:
    """Return (ok, reason). Refuses identical writes and bulk rewrites."""
    if before == after:
        return False, "identical content — no change detected"

    before_lines = before.splitlines()
    after_lines = after.splitlines()

    if len(before_lines) < _SMALL_FILE_THRESHOLD:
        return True, ""

    changed = sum(1 for a, b in zip(before_lines, after_lines, strict=False) if a != b)
    changed += abs(len(before_lines) - len(after_lines))
    ratio = changed / max(len(before_lines), 1)

    if ratio > _BULK_REWRITE_RATIO:
        return False, f"bulk-rewrite cap exceeded: {ratio:.0%} of lines changed"

    return True, ""


# ---------------------------------------------------------------------------
# Blob store
# ---------------------------------------------------------------------------


class BlobStore:
    """Stores fetched file bodies keyed by path + branch."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory
        self._dir.mkdir(parents=True, exist_ok=True)

    def _key(self, path: str, branch: str) -> Path:
        digest = hashlib.sha256(f"{path}\x00{branch}".encode()).hexdigest()
        return self._dir / digest

    def put(self, path: str, branch: str, body: str, sha: str = "") -> None:
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
            raise ValueError("GitHub blob SHA must contain exactly 40 hexadecimal characters")
        self._key(path, branch).write_text(json.dumps({"body": body, "sha": sha}))

    def get(self, path: str, branch: str) -> dict | None:
        key = self._key(path, branch)
        if not key.exists():
            return None
        return json.loads(key.read_text())


class ReadTargetStore:
    """One-shot target metadata passed from PreToolUse to PostToolUse."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory
        self._dir.mkdir(parents=True, exist_ok=True)

    def _key(self, path: str, branch: str) -> Path:
        digest = hashlib.sha256(f"{path}\x00{branch}".encode()).hexdigest()
        return self._dir / digest

    def put(self, path: str, branch: str, target: dict) -> None:
        self._key(path, branch).write_text(json.dumps(target))

    def pop(self, path: str, branch: str) -> dict | None:
        key = self._key(path, branch)
        if not key.exists():
            return None
        try:
            value = json.loads(key.read_text(encoding="utf-8"))
        finally:
            key.unlink(missing_ok=True)
        return value if isinstance(value, dict) else None


# ---------------------------------------------------------------------------
# Read target slicer
# ---------------------------------------------------------------------------


def slice_to_target(body: str, target: dict) -> tuple[str, str]:
    """Slice a file body to the named target. Returns (block, problem)."""
    lines = body.splitlines()

    if "tb_lines" in target:
        spec = str(target["tb_lines"])
        if "-" in spec:
            parts = spec.split("-", 1)
            start = int(parts[0]) - 1
            end = int(parts[1])
        else:
            n = int(spec)
            start, end = n - 1, n
        start = max(0, start)
        end = min(len(lines), end, start + HARD_MAX_TARGET_LINES)
        selected = lines[start:end]
        block = "\n".join(f"{i + start + 1}| {line}" for i, line in enumerate(selected))
        return block, ""

    if "tb_anchor" in target:
        anchor = str(target["tb_anchor"])
        matches = [i for i, line in enumerate(lines) if anchor in line]
        if not matches:
            return "", f"anchor is not present in the file: {anchor!r}"
        if len(matches) > 1:
            return "", f"anchor matches {len(matches)} lines — make it unique"
        anchor_line = matches[0]
        start = max(0, anchor_line - HARD_MAX_TARGET_LINES // 2)
        end = min(len(lines), start + HARD_MAX_TARGET_LINES)
        start = max(0, end - HARD_MAX_TARGET_LINES)
        selected = lines[start:end]
        block = "\n".join(f"{i + start + 1}| {line}" for i, line in enumerate(selected))
        return block, ""

    return "", "no target specified"


# ---------------------------------------------------------------------------
# CI URL detection
# ---------------------------------------------------------------------------

_CI_URL_RE = re.compile(
    r"(?:api\.github\.com|github\.com/)[^#\s]*"
    r"(?:/actions/|/check-runs?|/check-suites?|/statuses/|/commits/[^/?#]+/status|/artifacts|/workflow_runs)",
    re.IGNORECASE,
)
_PR_NUMBER_RE = re.compile(r"/pulls?/(\d+)")


def _is_ci_url(url: str) -> bool:
    return bool(_CI_URL_RE.search(url))


def _pr_number_from_url(url: str) -> int | None:
    m = _PR_NUMBER_RE.search(url)
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------------------
# Tool inventory
# ---------------------------------------------------------------------------

# Tools allowed with specific routing contracts.
CONTRACTS: dict[str, str] = {
    "create_or_update_file": "write-budget + delta-patch route",
    "search_code": "repository-scoped code search; explicit repository required",
    "create_pull_request": "pull request creation restricted to approved main or active stack base",
    "get_file_contents": "read with target narrowing; CI URLs return verdict",
    "pull_request_read": "CI check-status methods return verdict",
    "get_workflow_run_logs": "intercepted and denied; use scripts/prfail --pr for the filtered verdict",
    "list_workflow_run_artifacts": "intercepted and denied; use scripts/prfail --pr for the filtered verdict",
    "add_issue_comment": "issue comment write allowed",
    "add_reply_to_pull_request_comment": "PR comment reply allowed",
    "issue_read": "issue read allowed",
    "issue_write": "issue write allowed",
    "list_pull_requests": "PR list allowed",
    "list_issues": "issue list allowed",
    "list_commits": "commit list allowed",
    "get_commit": "commit read allowed",
    "list_branches": "branch list allowed",
    "create_branch": "branch creation restricted to approved base refs",
    "get_tag": "tag read allowed",
    "list_tags": "tag list allowed",
    "list_releases": "release list allowed",
    "get_latest_release": "latest release allowed",
    "get_release_by_tag": "release by tag allowed",
    "get_me": "user info allowed",
    "list_repository_collaborators": "collaborator list allowed",
    "get_teams": "team list allowed",
    "get_team_members": "team members allowed",
    "actions_list": "actions list allowed",
    "actions_get": "action get allowed",
    "actions_run_trigger": "action run trigger allowed",
    "get_check_run": "intercepted and denied; use scripts/prfail --pr for the filtered verdict",
    "get_job_logs": "intercepted and denied; use scripts/prfail --pr for the filtered verdict",
    "get_label": "label read allowed",
    "list_issue_fields": "issue fields allowed",
    "list_issue_types": "issue types allowed",
    "update_issue_comment": "issue comment update allowed",
    "update_pull_request": "PR update allowed",
    "update_pull_request_branch": "PR branch update allowed",
    "request_copilot_review": "copilot review request allowed",
    "resolve_review_thread": "review thread resolve allowed",
    "unresolve_review_thread": "review thread unresolve allowed",
    "run_secret_scanning": "secret scanning allowed",
    "sub_issue_write": "sub-issue write allowed",
    "disable_pr_auto_merge": "PR auto-merge disable allowed",
    "add_comment_to_pending_review": "pending review comment allowed",
}

# Tools explicitly denied. All values must be non-empty reason strings.
DENIED_TOOLS: dict[str, str] = {
    "push_files": "Blind multi-file overwrite is denied; use one SHA-bound file write.",
    "delete_file": "Destructive file deletion is denied by the repository write contract.",
    "merge_pull_request": "PR merges are a human-only action; no automated merge is permitted.",
    "enable_pr_auto_merge": "Enabling auto-merge is a merge action and is denied pending human approval.",
    "create_repository": "Repository creation requires explicit owner approval.",
    "fork_repository": "Repository forking requires explicit owner approval.",
    "pull_request_review_write": "Review submission is a human-only action.",
}

# Captured independently from the connected server's tools/list response.
# Keep this literal inventory separate from CONTRACTS and DENIED_TOOLS so a
# newly exposed server tool cannot become authorized by changing those maps.
VERIFIED_SERVER_TOOLS: frozenset[str] = frozenset(
    {
        "actions_get",
        "actions_list",
        "actions_run_trigger",
        "add_comment_to_pending_review",
        "add_issue_comment",
        "add_reply_to_pull_request_comment",
        "create_branch",
        "create_or_update_file",
        "search_code",
        "create_pull_request",
        "create_repository",
        "delete_file",
        "disable_pr_auto_merge",
        "enable_pr_auto_merge",
        "fork_repository",
        "get_check_run",
        "get_commit",
        "get_file_contents",
        "get_job_logs",
        "get_label",
        "get_latest_release",
        "get_me",
        "get_release_by_tag",
        "get_tag",
        "get_team_members",
        "get_teams",
        "get_workflow_run_logs",
        "issue_read",
        "issue_write",
        "list_branches",
        "list_commits",
        "list_issue_fields",
        "list_issue_types",
        "list_issues",
        "list_pull_requests",
        "list_releases",
        "list_repository_collaborators",
        "list_tags",
        "list_workflow_run_artifacts",
        "merge_pull_request",
        "pull_request_read",
        "pull_request_review_write",
        "push_files",
        "request_copilot_review",
        "resolve_review_thread",
        "run_secret_scanning",
        "sub_issue_write",
        "unresolve_review_thread",
        "update_issue_comment",
        "update_pull_request",
        "update_pull_request_branch",
    }
)


def unresolved_tools() -> frozenset[str]:
    """Return verified server tools without an explicit allow/deny decision."""
    return VERIFIED_SERVER_TOOLS - frozenset(CONTRACTS) - frozenset(DENIED_TOOLS)
