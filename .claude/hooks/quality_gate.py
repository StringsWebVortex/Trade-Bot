"""PostToolUse verification for GitHub-only feature-branch writes."""
from __future__ import annotations

import json
import re
import sys
from typing import Any


def _block(reason: str) -> dict[str, Any]:
    return {"decision": "block", "reason": reason[:4000]}


def _extract_commit_sha(value: Any) -> str | None:
    if isinstance(value, dict):
        for key in ("commit", "sha"):
            nested = value.get(key)
            if isinstance(nested, dict):
                sha = nested.get("sha")
                if isinstance(sha, str) and re.fullmatch(r"[0-9a-fA-F]{40}", sha):
                    return sha
            elif isinstance(nested, str) and re.fullmatch(r"[0-9a-fA-F]{40}", nested):
                return nested
        for nested in value.values():
            found = _extract_commit_sha(nested)
            if found:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = _extract_commit_sha(nested)
            if found:
                return found
    elif isinstance(value, str):
        match = re.search(r"\b[0-9a-fA-F]{40}\b", value)
        if match:
            return match.group(0)
        try:
            decoded = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return None
        return _extract_commit_sha(decoded)
    return None


def _remote_write_result(payload: dict[str, Any]) -> dict[str, Any]:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return _block("GitHub write result has malformed tool input; the write cannot be verified.")
    path = tool_input.get("path")
    branch = tool_input.get("branch")
    if (
        not isinstance(path, str)
        or not path.strip()
        or path != path.replace("\\", "/")
        or path.startswith("/")
        or re.match(r"^[A-Za-z]:", path)
        or ".." in path.split("/")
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
                "The authoritative scaffold, test, lint, type, coverage, architecture, security, and build gates run in CI. "
                "After the PR is opened or updated, retrieve its verdict with ./scripts/prfail --pr N."
            )
        }
    }


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, ValueError):
        print(json.dumps(_block("Quality Engineering received malformed hook input; the write is blocked.")))
        return 0
    if not isinstance(payload, dict):
        print(json.dumps(_block("Quality Engineering hook input must be a JSON object; the write is blocked.")))
        return 0
    tool_name = str(payload.get("tool_name") or "").lower()
    if tool_name.endswith("create_or_update_file"):
        print(json.dumps(_remote_write_result(payload)))
    elif tool_name in {"write", "edit", "multiedit", "notebookedit"}:
        print(json.dumps(_block("Native file-edit tools are denied; use the repository-scoped GitHub write route.")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
