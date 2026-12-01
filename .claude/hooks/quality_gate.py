"""PostToolUse adapter for remote GitHub write evidence and local QE gates."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT_SECONDS = 120
MAX_FINDINGS = 12


def _project_root() -> Path:
    configured = os.environ.get("CLAUDE_PROJECT_DIR")
    return Path(configured).resolve() if configured else Path(__file__).resolve().parents[2]


def _block(reason: str) -> dict[str, Any]:
    return {"decision": "block", "reason": reason[:4000]}


def _summarize(payload: dict[str, Any]) -> str:
    results = payload.get("results")
    if not isinstance(results, list):
        return "Quality Engineering returned an invalid result contract; the edit is not accepted."
    failed = [
        result for result in results
        if isinstance(result, dict)
        and result.get("blocking") is True
        and result.get("passed") is not True
    ]
    if not failed:
        return ""
    lines = ["Blocking Quality Engineering gates failed:"]
    for result in failed[:MAX_FINDINGS]:
        gate_id = str(result.get("id", "unknown"))
        detail = str(result.get("detail", "")).strip()
        lines.append(f"- {gate_id}: {detail}" if detail else f"- {gate_id}")
        findings = result.get("findings", [])
        if isinstance(findings, list):
            lines.extend(f"  - {str(item)[:300]}" for item in findings[:MAX_FINDINGS])
    return "\n".join(lines)


def _run_quality_gate(root: Path) -> dict[str, Any] | None:
    gate = root / ".claude/skills/quality-engineering/scripts/qe_gate.py"
    if not gate.is_file():
        return _block("Quality Engineering gate runner is missing; the edit is blocked.")
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(root) + (os.pathsep + existing if existing else "")
    try:
        completed = subprocess.run(
            [sys.executable, str(gate), "--json"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=DEFAULT_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _block(f"Quality Engineering exceeded its {DEFAULT_TIMEOUT_SECONDS}s timeout; the edit is blocked.")
    except OSError as exc:
        return _block(f"Quality Engineering could not start ({type(exc).__name__}); the edit is blocked.")

    try:
        payload = json.loads(completed.stdout)
    except (json.JSONDecodeError, TypeError):
        detail = completed.stderr.strip()[-1200:] or "no valid JSON result was returned"
        return _block(f"Quality Engineering result could not be verified: {detail}")

    if not isinstance(payload, dict):
        return _block("Quality Engineering returned a non-object result; the edit is blocked.")
    reason = _summarize(payload)
    if completed.returncode != 0 and not reason:
        reason = f"Quality Engineering exited with status {completed.returncode}; the edit is blocked."
    if reason:
        return _block(reason)
    return None


def _extract_commit_sha(value: Any) -> str | None:
    if isinstance(value, dict):
        commit = value.get("commit")
        if isinstance(commit, dict):
            sha = commit.get("sha")
            if isinstance(sha, str) and len(sha) == 40:
                return sha
        sha = value.get("sha")
        if isinstance(sha, str) and len(sha) == 40:
            return sha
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
        match = re.search(r"\b[0-9a-f]{40}\b", value, flags=re.IGNORECASE)
        if match:
            return match.group(0)
        try:
            decoded = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return None
        if decoded is not value:
            return _extract_commit_sha(decoded)
    return None


def _remote_write_result(payload: dict[str, Any]) -> dict[str, Any]:
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return _block("GitHub write result has malformed tool input; the write cannot be verified.")
    path = tool_input.get("path")
    branch = tool_input.get("branch")
    normalized_path = path.replace("\\\\", "/") if isinstance(path, str) else ""
    if (
        not isinstance(path, str)
        or not path.strip()
        or path != normalized_path
        or normalized_path.startswith("/")
        or re.match(r"^[A-Za-z]:", normalized_path)
        or ".." in normalized_path.split("/")
    ):
        return _block("GitHub write result has an unsafe or missing repository path.")
    if not isinstance(branch, str) or not branch.strip() or branch != branch.strip() or branch.startswith(("refs/", "origin/")) or branch in {"main", "master"}:
        return _block("GitHub write result is not bound to a named feature branch.")
    sha = _extract_commit_sha(payload.get("tool_response"))
    if not sha:
        return _block("GitHub write returned no verifiable commit SHA; do not assume the change was committed.")
    return {
        "hookSpecificOutput": {
            "additionalContext": (
                f"GitHub write verified: {path} on {branch}, commit {sha}. "
                "The authoritative scaffold, test, lint, type, coverage, and build gates run in CI. "
                "After the PR is opened or updated, retrieve its verdict with ./scripts/prfail --pr N."
            )
        }
    }


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, ValueError):
        print(json.dumps(_block("Quality Engineering received malformed hook input; the edit is blocked.")))
        return 0
    if not isinstance(payload, dict):
        print(json.dumps(_block("Quality Engineering hook input must be a JSON object; the edit is blocked.")))
        return 0
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        print(json.dumps(_block("Quality Engineering tool_input must be an object; the edit is blocked.")))
        return 0
    tool_name = str(payload.get("tool_name") or "").lower()
    if tool_name.endswith("create_or_update_file"):
        print(json.dumps(_remote_write_result(payload)))
        return 0
    file_path = tool_input.get("file_path")
    if not isinstance(file_path, str) or not file_path.strip():
        return 0

    root = _project_root()
    candidate = Path(file_path)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError):
        print(json.dumps(_block("Edited path is missing or outside the repository; Quality Engineering cannot verify it.")))
        return 0
    if not resolved.is_file():
        print(json.dumps(_block("Edited path is not a regular file; Quality Engineering cannot verify it.")))
        return 0

    decision = _run_quality_gate(root)
    if decision is not None:
        print(json.dumps(decision))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
