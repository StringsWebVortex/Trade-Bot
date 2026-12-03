"""GitHub route contract — tool inventory, delta patch, write budget, blob store."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DELTA_SENTINEL = "##CLAUDE-DELTA##"
HARD_MAX_DELTA_BLOCKS = 20
HARD_MAX_TARGET_LINES = 80
MAX_CACHED_BODY_BYTES = 2_000_000
BLOB_TTL_SECONDS = 86_400
READ_TARGET_TTL_SECONDS = 600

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
            reason=(f"at most {HARD_MAX_DELTA_BLOCKS} delta blocks are allowed; got {len(blocks)}"),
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
# Private hook state directories
# ---------------------------------------------------------------------------


def _prepare_private_directory(directory: Path) -> None:
    requested = Path(os.path.abspath(directory))
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        resolved = directory.resolve(strict=True)
    except OSError as exc:
        raise ValueError("hook state directory cannot be resolved") from exc
    if resolved != requested or not directory.is_dir():
        raise ValueError("hook state directory must not traverse a symlink")
    directory.chmod(0o700)


# ---------------------------------------------------------------------------
# Blob store
# ---------------------------------------------------------------------------


class BlobStore:
    """Stores fetched file bodies in owner-only, atomic state files."""

    def __init__(self, directory: Path) -> None:
        _prepare_private_directory(directory)
        self._dir = directory

    def _key(self, path: str, branch: str) -> Path:
        digest = hashlib.sha256(f"{path}\x00{branch}".encode()).hexdigest()
        return self._dir / digest

    def put(self, path: str, branch: str, body: str, sha: str = "") -> None:
        if not path or not branch or not isinstance(body, str) or not isinstance(sha, str):
            raise ValueError("blob cache requires a path, branch, body, and GitHub SHA")
        if not re.fullmatch(r"[0-9a-f]{40}", sha, re.IGNORECASE):
            raise ValueError("blob cache requires a full 40-character GitHub blob SHA")
        if len(body.encode("utf-8")) > MAX_CACHED_BODY_BYTES:
            raise ValueError("fetched file exceeds the 2 MB bounded-write cache limit")
        now = time.time()
        for cached in self._dir.iterdir():
            try:
                if (
                    cached.is_file()
                    and not cached.is_symlink()
                    and now - cached.stat().st_mtime > BLOB_TTL_SECONDS
                ):
                    cached.unlink()
            except OSError:
                continue
        key = self._key(path, branch)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self._dir, prefix=".blob-", delete=False
        ) as handle:
            json.dump({"body": body, "sha": sha}, handle)
            temporary = Path(handle.name)
        try:
            temporary.chmod(0o600)
            os.replace(temporary, key)
        finally:
            temporary.unlink(missing_ok=True)

    def get(self, path: str, branch: str) -> dict | None:
        key = self._key(path, branch)
        if key.is_symlink() or not key.is_file():
            return None
        try:
            if time.time() - key.stat().st_mtime > BLOB_TTL_SECONDS:
                key.unlink(missing_ok=True)
                return None
            key.chmod(0o600)
            value = json.loads(key.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(value, dict) or not isinstance(value.get("body"), str):
            return None
        if not isinstance(value.get("sha"), str) or not re.fullmatch(
            r"[0-9a-f]{40}", value["sha"], re.IGNORECASE
        ):
            return None
        if len(value["body"].encode("utf-8")) > MAX_CACHED_BODY_BYTES:
            return None
        return value


class ReadTargetStore:
    """One-shot store for private bounded-read targets removed before MCP dispatch."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory
        self._dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        with suppress(OSError):
            self._dir.chmod(0o700)

    def _key(self, path: str, branch: str) -> Path:
        digest = hashlib.sha256(f"{path}\x00{branch}".encode()).hexdigest()
        return self._dir / digest

    def put(self, path: str, branch: str, target: dict) -> None:
        problem = validate_read_target(target)
        if not path or not branch or problem:
            raise ValueError(problem or "read target requires a path and branch")
        key = self._key(path, branch)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self._dir, prefix=".target-", delete=False
        ) as handle:
            json.dump(target, handle)
            temporary = Path(handle.name)
        try:
            temporary.chmod(0o600)
            os.replace(temporary, key)
        finally:
            temporary.unlink(missing_ok=True)

    def pop(self, path: str, branch: str) -> dict | None:
        key = self._key(path, branch)
        if key.is_symlink() or not key.is_file():
            return None
        try:
            if time.time() - key.stat().st_mtime > READ_TARGET_TTL_SECONDS:
                key.unlink(missing_ok=True)
                return None
            key.chmod(0o600)
            value = json.loads(key.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            value = None
        with suppress(OSError):
            key.unlink()
        return value if isinstance(value, dict) else None


# ---------------------------------------------------------------------------
# Read target validation and slicer
# ---------------------------------------------------------------------------


def validate_read_target(target: dict) -> str:
    if not isinstance(target, dict) or len(target) != 1:
        return "exactly one bounded-read target is required"
    if "tb_lines" in target:
        spec = target["tb_lines"]
        if not isinstance(spec, str) or not re.fullmatch(r"[1-9][0-9]*(?:-[1-9][0-9]*)?", spec):
            return "tb_lines must be a positive line number or positive start-end range"
        parts = spec.split("-", 1)
        start = int(parts[0])
        end = int(parts[1]) if len(parts) == 2 else start
        if end < start:
            return "tb_lines range end must be greater than or equal to its start"
        return ""
    if "tb_anchor" in target:
        anchor = target["tb_anchor"]
        if (
            not isinstance(anchor, str)
            or not anchor.strip()
            or len(anchor) > 256
            or "\n" in anchor
            or "\r" in anchor
        ):
            return "tb_anchor must be a non-empty, single-line string of at most 256 characters"
        return ""
    return "unrecognized bounded-read target"


def slice_to_target(body: str, target: dict) -> tuple[str, str]:
    """Slice a file body to the named target. Returns (block, problem)."""
    problem = validate_read_target(target)
    if problem:
        return "", problem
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
        anchor = str(target["tb_anchor"]).strip()
        if not anchor:
            return "", "anchor must be a non-empty string"
        matches = [i for i, line in enumerate(lines) if anchor in line]
        if not matches:
            return "", "anchor is not present in the file"
        if len(matches) > 1:
            return "", f"anchor matches {len(matches)} lines — make it unique"
        index = matches[0]
        start = max(0, index - 10)
        end = min(len(lines), index + 11, start + HARD_MAX_TARGET_LINES)
        selected = lines[start:end]
        block = "\n".join(f"{i + start + 1}| {line}" for i, line in enumerate(selected))
        return block, ""

    return "", "no target specified"


# ---------------------------------------------------------------------------
# CI URL detection
# ---------------------------------------------------------------------------

_CI_URL_RE = re.compile(
    r"(?:api\.github\.com|github\.com/)[^#\s]*"
    r"(?:/actions/|/check-runs?|/check-suites?|/statuses/|/artifacts|/workflow_runs)",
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
    "get_file_contents": "repository-scoped read with target narrowing; CI URLs denied",
    "search_code": "repository-scoped code search",
    "create_pull_request": "pull request creation restricted to main",
    "pull_request_read": "CI check-status methods return verdict",
    "get_workflow_run_logs": "CI log — verdict only",
    "list_workflow_run_artifacts": "CI artifact listing — verdict only",
    "add_issue_comment": "issue comment write allowed",
    "add_reply_to_pull_request_comment": "PR comment reply allowed",
    "issue_read": "issue read allowed",
    "issue_write": "issue write allowed",
    "list_pull_requests": "PR list allowed",
    "list_issues": "issue list allowed",
    "list_commits": "commit list allowed",
    "get_commit": "commit read allowed",
    "list_branches": "branch list allowed",
    "create_branch": "branch create allowed",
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
    "get_check_run": "check run read allowed",
    "get_job_logs": "job logs read allowed",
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
    "enable_pr_auto_merge": "PR auto-merge enable allowed",
    "add_comment_to_pending_review": "pending review comment allowed",
}

# Tools explicitly denied. All values must be non-empty reason strings.
DENIED_TOOLS: dict[str, str] = {
    "push_files": "Blind multi-file overwrite bypasses the write-budget and delta-patch contract.",
    "delete_file": "Destructive file deletion requires a governance review outside this session.",
    "merge_pull_request": "PR merges are a human-only action; no automated merge is permitted.",
    "create_repository": "Repository creation requires explicit owner approval.",
    "fork_repository": "Repository forking requires explicit owner approval.",
    "pull_request_review_write": "Review submission is a human-only action.",
}

# Full verified inventory: every tool the connected server exposes.
# Must equal the union of CONTRACTS and DENIED_TOOLS keys.
VERIFIED_SERVER_TOOLS: frozenset[str] = frozenset(CONTRACTS) | frozenset(DENIED_TOOLS)


def unresolved_tools() -> frozenset[str]:
    """Return tools in VERIFIED_SERVER_TOOLS not covered by any contract or denial."""
    return VERIFIED_SERVER_TOOLS - frozenset(CONTRACTS) - frozenset(DENIED_TOOLS)
