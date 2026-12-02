"""Git ref helpers for the quality-engineering registry scaffolder."""
from __future__ import annotations

import json
import subprocess
from pathlib import PurePosixPath


class GitUnavailable(RuntimeError):
    """Raised when git is unavailable or the repo root cannot be determined."""


def _git(repo: str, *args: str, stdin: str | None = None) -> str:
    """Run a git command and return its stdout as a string."""
    cmd = ["git", "-C", repo, *args]
    try:
        result = subprocess.run(
            cmd,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if result.returncode != 0:
            raise GitUnavailable(result.stderr.strip() or f"git {args[0]} failed")
        return result.stdout
    except FileNotFoundError:
        raise GitUnavailable("git is not installed") from None
    except subprocess.TimeoutExpired:
        raise GitUnavailable("git timed out") from None


def list_refs(repo: str) -> list[str]:
    """List local and fetched remote branches, excluding tags and detached HEAD."""
    output = _git(
        repo,
        "for-each-ref",
        "--format=%(refname)",
        "refs/heads",
        "refs/remotes/origin",
    )
    return sorted({line.strip() for line in output.splitlines() if line.strip()})


def registry_entries_at_ref(repo: str, ref: str) -> list[dict]:
    """Read the base registry plus every entry overlay at one Git ref."""
    try:
        base_text = _git(repo, "show", f"{ref}:config/quality_registry.json")
        base = json.loads(base_text)
    except json.JSONDecodeError as exc:
        raise GitUnavailable(f"invalid quality registry JSON at {ref}: {exc}") from exc
    except GitUnavailable:
        raise

    if not isinstance(base, dict) or not isinstance(base.get("entries"), list):
        raise GitUnavailable(f"quality registry at {ref} has no entries array")

    entries = list(base["entries"])
    try:
        overlay_paths = _git(
            repo,
            "ls-tree",
            "-r",
            "--name-only",
            ref,
            "--",
            "config/quality_registry.d",
        ).splitlines()
    except GitUnavailable:
        return entries

    for raw_path in sorted(path.strip() for path in overlay_paths if path.strip().endswith(".json")):
        path = PurePosixPath(raw_path)
        if path.parent.as_posix() != "config/quality_registry.d":
            raise GitUnavailable(f"unexpected registry overlay path at {ref}: {raw_path}")
        try:
            overlay_text = _git(repo, "show", f"{ref}:{raw_path}")
            entry = json.loads(overlay_text)
        except json.JSONDecodeError as exc:
            raise GitUnavailable(f"invalid registry overlay {raw_path} at {ref}: {exc}") from exc
        if not isinstance(entry, dict) or entry.get("id") != path.stem:
            raise GitUnavailable(f"registry overlay {raw_path} at {ref} has a mismatched id")
        entries.append(entry)
    return entries
