"""Post-edit hook that executes the configured blocking quality gates."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

_GATE = Path(".claude/skills/quality-engineering/scripts/qe_gate.py")


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"quality_gate: refusing malformed hook input: {exc}", file=sys.stderr)
        return 2

    tool_input = payload.get("tool_input") or {}
    file_path = tool_input.get("file_path", "")
    if not isinstance(file_path, str) or not file_path:
        return 0

    project_dir = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd()).resolve()
    candidate = Path(file_path)
    if not candidate.is_absolute():
        candidate = project_dir / candidate
    try:
        candidate.resolve().relative_to(project_dir)
    except ValueError:
        print("quality_gate: edited path is outside the project; refusing", file=sys.stderr)
        return 2

    gate = project_dir / _GATE
    if not gate.is_file():
        print(f"quality_gate: required gate runner is missing: {_GATE}", file=sys.stderr)
        return 2

    try:
        result = subprocess.run(
            [sys.executable, str(gate), "--json"],
            cwd=project_dir,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"quality_gate: gate execution failed: {exc}", file=sys.stderr)
        return 2

    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    if result.returncode:
        print("quality_gate: blocking quality gate failed; edit is not accepted", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
