"""Tests for linting the exact remote GitHub write payload."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude/hooks/post_edit_check.sh"


def fake_ruff(tmp_path: Path, exit_code: int = 0) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    args_file = tmp_path / "ruff-args.txt"
    stdin_file = tmp_path / "ruff-stdin.txt"
    executable = bin_dir / "ruff"
    executable.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$@\" > '{args_file}'\n"
        f"cat > '{stdin_file}'\n"
        f"exit {exit_code}\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    return bin_dir, args_file


def run_hook(tmp_path: Path, tool_input: dict, *, exit_code: int = 0):
    bin_dir, args_file = fake_ruff(tmp_path, exit_code)
    env = os.environ.copy()
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    payload = {"tool_name": "mcp__github__create_or_update_file", "tool_input": tool_input}
    return subprocess.run(
        ["bash", str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    ), args_file


def test_hook_has_valid_bash_syntax():
    result = subprocess.run(["bash", "-n", str(HOOK)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_python_write_is_linted_from_submitted_content(tmp_path):
    result, args_file = run_hook(tmp_path, {"path": "src/example.py", "content": "value = 42\n"})
    assert result.returncode == 0
    args = args_file.read_text(encoding="utf-8")
    assert "--stdin-filename" in args
    assert "src/example.py" in args
    assert (tmp_path / "ruff-stdin.txt").read_text(encoding="utf-8") == "value = 42\n"


def test_missing_full_content_fails_closed(tmp_path):
    result, _ = run_hook(tmp_path, {"path": "src/example.py"})
    assert result.returncode == 2
    assert "full content" in result.stderr


def test_parent_traversal_path_fails_closed(tmp_path):
    result, _ = run_hook(tmp_path, {"path": "../outside.py", "content": "x = 1\n"})
    assert result.returncode == 2
    assert "unsafe repository path" in result.stderr


def test_linter_failure_is_reported(tmp_path):
    result, _ = run_hook(tmp_path, {"path": "src/example.py", "content": "bad syntax !!!\n"}, exit_code=1)
    assert result.returncode == 2
    assert "Lint failed" in result.stderr


def test_unknown_file_extension_is_a_successful_noop(tmp_path):
    result, _ = run_hook(tmp_path, {"path": "config/example.json", "content": '{"ok": true}\n'})
    assert result.returncode == 0
