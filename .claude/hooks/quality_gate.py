"""PostToolUse adapter that verifies remote GitHub write evidence; CI owns quality gates."""
from __future__ import annotations

import json
import re
import sys
from typing import Any

REPOSITORY = "StringsWebVortex/Trade-Bot"


def _block(reason: str) -> dict[str, Any]:
    return {"decision": "block", "reason": reason[:4000]}


def _valid_sha(value: Any) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{40}", value):
        return value
    return None


def _extract_commit_sha(value: Any) -> str | None:
    """Accept commit SHA fields only; never mistake a content/blob SHA for a commit."""
    if isinstance(value, str):
        raw = _valid_sha(value.strip())
        if raw:
            return raw
        try:
            decoded = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            match = re.search(
                r"""\bcommit(?:[_\s-]?sha)?\s*[:=]\s*["']?([0-9a-fA-F]{40})\b""",
                value,
                flags=re.IGNORECASE,
            )
            return match.group(1) if match else None
        return _extract_commit_sha(decoded)
    if isinstance(value, list):
        for item in value:
            sha = _extract_commit_sha(item)
            if sha:
                return sha
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                sha = _extract_commit_sha(item["text"])
                if sha:
                    return sha
        return None
    if not isinstance(value, dict):
        return None
    commit = value.get("commit")
    if isinstance(commit, dict):
        sha = _valid_sha(commit.get("sha"))
        if sha:
            return sha
    elif isinstance(commit, str):
        sha = _valid_sha(commit)
        if sha:
            return sha
    for key in ("commit_sha", "commitSha"):
        sha = _valid_sha(value.get(key))
        if sha:
            return sha
    if not any(key in value for key in ("content", "content_sha", "contentSha")):
        sha = _valid_sha(value.get("sha"))
        if sha:
            return sha
    for key in ("result", "data", "response"):
        sha = _extract_commit_sha(value.get(key))
        if sha:
            return sha
    blocks = value.get("content")
    if isinstance(blocks, list):
        for block in blocks:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                sha = _extract_commit_sha(block["text"])
                if sha:
                    return sha
    return None


def _repository_name(tool_input: dict[str, Any]) -> str:
    for key in ("repository_full_name", "repo_full_name", "repository_name"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().strip("/")
    owner, name = tool_input.get("owner"), tool_input.get("repo")
    if isinstance(owner, str) and isinstance(name, str) and owner and name:
        return f"{owner}/{name}"
    return ""


def _remote_write_result(payload: dict[str, Any]) -> dict[str, Any]:
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return _block("GitHub write result has malformed tool input; the write cannot be verified.")
    if _repository_name(tool_input) != REPOSITORY:
        return _block(f"GitHub write result is not scoped to {REPOSITORY}.")
    path = tool_input.get("path")
    branch = tool_input.get("branch")
    normalized_path = path.replace("\\", "/") if isinstance(path, str) else ""
    if (
        not isinstance(path, str)
        or not path.strip()
        or path != normalized_path
        or normalized_path.startswith("/")
        or re.match(r"^[A-Za-z]:", normalized_path)
        or any(part in {"", ".", ".."} for part in normalized_path.split("/"))
    ):
        return _block("GitHub write result has an unsafe or missing repository path.")
    if (
        not isinstance(branch, str)
        or not branch.strip()
        or branch != branch.strip()
        or branch.startswith(("refs/", "origin/"))
        or branch in {"main", "master"}
    ):
        return _block("GitHub write result is not bound to a named feature branch.")
    sha = _extract_commit_sha(payload.get("tool_response"))
    if not sha:
        return _block("GitHub write returned no verifiable commit SHA; do not assume the change was committed.")
    return {
        "hookSpecificOutput": {
            "additionalContext": (
                f"GitHub write verified: {path} on {branch}, commit {sha}. "
                "The authoritative scaffold, test, lint, type, coverage, architecture, and build gates run in CI. "
                "After the PR is opened or updated, retrieve its verdict with ./scripts/prfail --pr N."
            )
        }
    }


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, ValueError):
        print(json.dumps(_block("Quality Engineering received malformed hook input; the write cannot be verified.")))
        return 0
    if not isinstance(payload, dict):
        print(json.dumps(_block("Quality Engineering hook input must be a JSON object; the write cannot be verified.")))
        return 0
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        print(json.dumps(_block("Quality Engineering tool_input must be an object; the write cannot be verified.")))
        return 0
    tool_name = str(payload.get("tool_name") or "").lower()
    if not tool_name.endswith("create_or_update_file"):
        return 0
    print(json.dumps(_remote_write_result(payload)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
