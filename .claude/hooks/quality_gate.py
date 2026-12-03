"""PostToolUse notice for the canonical GitHub file-write route.

The remote write has already committed. GitHub Actions is authoritative for
scaffold, registry, type, architecture, and test verification.
"""

from __future__ import annotations

import json
import re
import sys


def _safe_label(value: object, fallback: str = "<unknown>") -> str:
    label = " ".join(str(value).split())
    return label[:256] if label else fallback


def _valid_commit_sha(value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value, re.IGNORECASE):
        return value
    return None


def _commit_sha_from_response(response: object) -> str | None:
    pending = [response]
    visited = 0
    while pending and visited < 32:
        current = pending.pop()
        visited += 1
        if isinstance(current, str):
            try:
                decoded = json.loads(current)
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(decoded, (dict, list)):
                pending.append(decoded)
            continue
        if isinstance(current, list):
            pending.extend(
                item.get("text")
                for item in current
                if isinstance(item, dict)
                and item.get("type") == "text"
                and isinstance(item.get("text"), str)
            )
            continue
        if not isinstance(current, dict):
            continue
        commit = current.get("commit")
        if isinstance(commit, dict):
            sha = _valid_commit_sha(commit.get("sha"))
            if sha:
                return sha
        sha = _valid_commit_sha(current.get("commit_sha"))
        if sha:
            return sha
        for key in ("structuredContent", "result", "data", "content"):
            nested = current.get(key)
            if isinstance(nested, (dict, list, str)):
                pending.append(nested)
    return None


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except (json.JSONDecodeError, ValueError):
        print("quality_gate: degraded; malformed PostToolUse payload", file=sys.stderr)
        return 0
    if not isinstance(payload, dict):
        print("quality_gate: degraded; PostToolUse payload is not an object", file=sys.stderr)
        return 0

    if payload.get("tool_name") != "mcp__github__create_or_update_file":
        return 0

    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}
    path = _safe_label(tool_input.get("path"))
    branch = _safe_label(tool_input.get("branch") or tool_input.get("branch_name"))
    sha = _commit_sha_from_response(payload.get("tool_response"))
    context = (
        f"GitHub file write completed for {path} on {branch}. "
        "The local checkout was not changed. Do not claim verification from the write response. "
        "Wait for the required GitHub Actions CI, Security, CodeQL, and coverage gates. "
        "Use ./scripts/prfail --pr <PR_NUMBER> for bounded CI diagnostics."
    )
    if sha:
        context += f" Commit SHA: {sha}."
    else:
        context += " Commit SHA: <not returned>."
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": context,
                }
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
