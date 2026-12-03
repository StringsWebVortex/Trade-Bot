"""Durable agent reliability and failure-lineage control.

State is stored in the Git common directory so evidence cannot dirty the
worktree. Completion can require a green CI verdict for the exact HEAD.

Registry: GOV-057, GOV-063.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.agent_control.store import default_state_dir

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR", Path(__file__).resolve().parents[2])).resolve()
MAX_EVENTS = 200
REPEAT_LIMIT = 3


@dataclass(frozen=True, slots=True)
class ReliabilityResult:
    ok: bool
    blockers: tuple[str, ...] = ()


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _git_common_dir() -> Path:
    proc = subprocess.run(
        ["git", "rev-parse", "--git-common-dir"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode:
        return ROOT / ".git"
    value = Path(proc.stdout.strip())
    return value if value.is_absolute() else (ROOT / value).resolve()


def state_path() -> Path:
    return default_state_dir(_git_common_dir()) / "reliability.json"


@contextlib.contextmanager
def _locked() -> Iterator[Path]:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield path
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class ReliabilityStateError(RuntimeError):
    """The reliability file exists but cannot be trusted (AGT-007): fail closed."""


def _quarantine(path: Path) -> None:
    backup = path.with_suffix(".corrupt")
    if backup.exists():
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        backup = path.with_name(f"{path.name}.corrupt.{stamp}")
        collision = 0
        while backup.exists():
            collision += 1
            backup = path.with_name(f"{path.name}.corrupt.{stamp}.{collision}")
    with contextlib.suppress(OSError):
        path.replace(backup)


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"version": 1, "events": [], "ci": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        _quarantine(path)
        raise ReliabilityStateError(f"reliability state {path} is unreadable: {exc}") from exc
    if not isinstance(data, dict):
        _quarantine(path)
        raise ReliabilityStateError(f"reliability state {path} is not an object")
    events = data.get("events", [])
    ci = data.get("ci", {})
    if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
        _quarantine(path)
        raise ReliabilityStateError(f"reliability state {path} has invalid events")
    if not isinstance(ci, dict) or any(not isinstance(record, dict) for record in ci.values()):
        _quarantine(path)
        raise ReliabilityStateError(f"reliability state {path} has invalid CI records")
    data.setdefault("version", 1)
    data.setdefault("events", [])
    data.setdefault("ci", {})
    return data


def _save(path: Path, data: dict[str, Any]) -> None:
    fd, name = tempfile.mkstemp(prefix=".reliability-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _clean(value: object, limit: int = 2400) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text.strip()[:limit]


def fingerprint(*parts: object) -> str:
    raw = "\x1f".join(_clean(part, 1000) for part in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def record_tool_failure(
    *,
    tool: str,
    summary: str,
    command: str = "",
    task_id: str | None = None,
    head_sha: str | None = None,
) -> dict[str, Any]:
    if task_id is None or head_sha is None:
        active_task, active_head = _active_context()
        task_id = task_id or active_task
        head_sha = head_sha or active_head
    fp = fingerprint("tool", tool, re.sub(r"\s+", " ", command), summary)
    with _locked() as path:
        data = _load(path)
        previous = [
            event
            for event in data["events"]
            if event.get("fingerprint") == fp and event.get("status") != "resolved"
        ]
        count = len(previous) + 1
        event = {
            "id": f"FAIL-{fp[:8]}-{len(data['events']) + 1}",
            "kind": "tool",
            "status": "repeat" if count >= REPEAT_LIMIT else "open",
            "fingerprint": fp,
            "repeat_count": count,
            "tool": _clean(tool, 200),
            "command": _clean(command, 1000),
            "summary": _clean(summary),
            "task_id": task_id,
            "head_sha": head_sha,
            "created_at": _now(),
        }
        data["events"] = (data["events"] + [event])[-MAX_EVENTS:]
        _save(path, data)
        return event


def _active_context() -> tuple[str | None, str | None]:
    """Resolve the active task and current HEAD without importing Workspace."""
    proc = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode:
        return None, None
    worktree = Path(proc.stdout.strip())
    common = _git_common_dir()
    try:
        from src.agent_control.store import TaskStore, default_state_dir

        store = TaskStore(default_state_dir(common))
        task_id = store.active_task_id(str(worktree.resolve()))
    except Exception:
        task_id = None
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return task_id, head.stdout.strip() if head.returncode == 0 else None


def record_ci_verdict(
    *,
    sha: str,
    pr: int,
    status: str,
    failed_checks: list[str] | tuple[str, ...] = (),
    notice: str = "",
) -> dict[str, Any]:
    if status not in {"green", "failed", "pending", "unknown"}:
        raise ValueError(f"invalid CI status: {status}")
    with _locked() as path:
        data = _load(path)
        old = data["ci"].get(sha, {})
        failed_check_names = [str(value) for value in failed_checks]
        record = {
            "sha": sha,
            "pr": int(pr),
            "status": status,
            "failed_checks": failed_check_names,
            "notice": _clean(notice),
            "updated_at": _now(),
            "attempt": int(old.get("attempt", 0)) + 1,
        }
        data["ci"][sha] = record
        if status == "green":
            for event in data["events"]:
                if event.get("kind") == "ci" and event.get("status") in {"open", "repeat"}:
                    event["status"] = "resolved"
                    event["resolved_by_sha"] = sha
                    event["resolved_at"] = _now()
        else:
            fp = fingerprint(
                "ci", pr, ",".join(failed_check_names), re.sub(r"\s+", " ", notice)
            )
            previous = [event for event in data["events"] if event.get("fingerprint") == fp]
            data["events"].append(
                {
                    "id": f"CI-{sha[:12]}-{fp[:8]}",
                    "kind": "ci",
                    "status": "repeat" if len(previous) + 1 >= REPEAT_LIMIT else "open",
                    "fingerprint": fp,
                    "repeat_count": len(previous) + 1,
                    "pr": pr,
                    "head_sha": sha,
                    "failed_checks": record["failed_checks"],
                    "summary": _clean(notice),
                    "created_at": _now(),
                }
            )
            data["events"] = data["events"][-MAX_EVENTS:]
        _save(path, data)
        return record


def record_ci_from_notice(*, sha: str, pr: int, notice: str) -> dict[str, Any]:
    lower = notice.lower()
    if "workflow succeeded" in lower or "all checks green" in lower:
        return record_ci_verdict(sha=sha, pr=pr, status="green", notice=notice)
    if "still running" in lower:
        return record_ci_verdict(sha=sha, pr=pr, status="pending", notice=notice)
    failed = [
        f"{match.group(1)} / {match.group(2)}"
        for match in re.finditer(
            r"^\*\*(.+?) / (.+?)\*\* — (?:failure|cancelled|timed_out|neutral|skipped|action_required|stale|no verdict)",
            notice,
            re.MULTILINE,
        )
    ]
    return record_ci_verdict(
        sha=sha,
        pr=pr,
        status="failed",
        failed_checks=sorted(set(failed)) or ["non-green CI"],
        notice=notice,
    )


def gate(
    *,
    task_id: str | None,
    head_sha: str | None,
    requires_ci: bool,
) -> ReliabilityResult:
    if not requires_ci:
        return ReliabilityResult(True)
    if not head_sha:
        return ReliabilityResult(False, ("reliability: HEAD unavailable",))
    try:
        with _locked() as path:
            data = _load(path)
    except ReliabilityStateError as exc:
        return ReliabilityResult(False, (f"reliability: {exc}",))
    ci = data.get("ci", {}).get(head_sha)
    if not ci:
        return ReliabilityResult(
            False,
            (
                f"reliability: no CI verdict for HEAD {head_sha[:12]}; run ./scripts/prfail --pr <PR_NUMBER>",
            ),
        )
    if ci.get("status") != "green":
        return ReliabilityResult(
            False,
            (
                f"reliability: CI for HEAD {head_sha[:12]} is {ci.get('status')}; "
                f"failed checks: {', '.join(ci.get('failed_checks') or ['unknown'])}",
            ),
        )
    repeats = [
        event
        for event in data.get("events", [])
        if event.get("status") == "repeat"
        and (event.get("task_id") == task_id or event.get("kind") == "ci")
        and event.get("head_sha") == head_sha
    ]
    if repeats:
        return ReliabilityResult(
            False, ("reliability: repeated failure remains unresolved at HEAD",)
        )
    return ReliabilityResult(True)


def ci_is_green(sha: str | None) -> bool:
    """True only when a ``scripts/prfail`` verdict recorded in the reliability
    store says CI is green for exactly ``sha`` (AGT-003: agent attestation alone is not proof)."""
    if not sha:
        return False
    try:
        with _locked() as path:
            data = _load(path)
    except ReliabilityStateError:
        return False
    ci = data.get("ci")
    if not isinstance(ci, dict):
        return False
    verdict = ci.get(sha)
    return isinstance(verdict, dict) and verdict.get("status") == "green"


def snapshot() -> dict[str, Any]:
    with _locked() as path:
        return _load(path)
