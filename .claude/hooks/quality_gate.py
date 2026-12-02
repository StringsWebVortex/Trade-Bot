"""Run the scaffold and registry contracts after relevant edits."""
from __future__ import annotations

import json
import os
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

    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or ROOT).resolve()
    raw_path = (payload.get("tool_input") or {}).get("file_path", "")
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
    if relative == ".claude/settings.json" or relative.startswith(".claude/"):
        checks.append([sys.executable, "scripts/claude/validate_scaffold.py", "--root", str(root)])
    if (
        relative in {"config/quality_registry.json", "config/quality_registry.schema.json"}
        or relative.startswith("config/quality_registry.d/")
        or relative.startswith(".claude/skills/quality-engineering/")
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
