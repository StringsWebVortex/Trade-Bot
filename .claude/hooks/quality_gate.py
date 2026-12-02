"""Run the scaffold and registry contracts after relevant edits."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _inside_root(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _safe_label(value: object, limit: int = 240) -> str:
    text = str(value).replace("\\r", " ").replace("\\n", " ").replace("\\t", " ")
    return " ".join(text.split())[:limit] or "<unknown>"


def _run(command: list[str], root: Path) -> tuple[int, str]:
    result = subprocess.run(
        command,
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    output = (result.stdout + result.stderr).strip()
    return result.returncode, output


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"quality_gate: invalid hook payload: {exc}", file=sys.stderr)
        return 2
    if not isinstance(payload, dict):
        print("quality_gate: hook payload must be an object", file=sys.stderr)
        return 2

    tool_name = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}
    if tool_name.lower().endswith("create_or_update_file"):
        path = _safe_label(tool_input.get("path", "<unknown>"))
        branch = _safe_label(tool_input.get("branch", "<unknown>"))
        response = payload.get("tool_response")
        if isinstance(response, str):
            try:
                response = json.loads(response)
            except json.JSONDecodeError:
                response = {}
        if isinstance(response, dict) and isinstance(response.get("result"), dict):
            response = response["result"]
        commit = response.get("commit", {}) if isinstance(response, dict) else {}
        candidate_sha = (
            (commit.get("sha") if isinstance(commit, dict) else None)
            or (commit.get("commit_sha") if isinstance(commit, dict) else None)
            or (response.get("commit_sha") if isinstance(response, dict) else None)
            or (response.get("sha") if isinstance(response, dict) else None)
        )
        commit_sha = candidate_sha.lower() if isinstance(candidate_sha, str) and re.fullmatch(r"[0-9a-fA-F]{40}", candidate_sha) else "<not returned>"
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": (
                    f"Remote GitHub write recorded: {path} on {branch}; commit {commit_sha}. "
                    "The local checkout was not changed. GitHub Actions must validate the committed "
                    "branch before completion. Use ./scripts/prfail --pr <PR_NUMBER> for the bounded CI report."
                ),
            }
        }))
        return 0

    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or ROOT).resolve()
    raw_path = tool_input.get("file_path", "")
    if not isinstance(raw_path, str) or not raw_path:
        return 0
    changed = Path(raw_path)
    if not changed.is_absolute():
        changed = root / changed
    if not _inside_root(changed, root):
        print("quality_gate: edited path is outside the repository", file=sys.stderr)
        return 2

    relative = changed.resolve().relative_to(root).as_posix()
    checks: list[list[str]] = []
    if (
        relative in {
            "CLAUDE.md", "CODEOWNERS", "config/command_policy.json",
            "config/command_policy.schema.json", "config/observation_boundary.json",
            "config/observation_boundary.schema.json", "scripts/claude/validate_scaffold.py",
        }
        or relative.startswith((".claude/", "scripts/claude/", "tests/claude/"))
    ):
        checks.append([sys.executable, "scripts/claude/validate_scaffold.py", "--root", str(root)])
    if (
        relative in {
            "config/quality_registry.json", "config/quality_registry.schema.json",
            "src/quality/registry.py",
        }
        or relative.startswith("config/quality_registry.d/")
        or relative.startswith(".claude/skills/quality-engineering/")
        or relative.startswith("docs/quality/change-plans/")
    ):
        checks.append([
            sys.executable,
            ".claude/skills/quality-engineering/scripts/qe_evidence.py",
            "--root",
            str(root),
        ])

    for command in checks:
        code, output = _run(command, root)
        if output:
            print(output, file=sys.stderr if code else sys.stdout)
        if code:
            print(f"quality_gate: blocked edit to {relative}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
