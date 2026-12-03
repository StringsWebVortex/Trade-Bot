"""PostToolUseFailure hook: bounded, redacted context without replacing native failure."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

try:
    from common.command_schema import redact
except Exception:  # Never fall back to exposing an unredacted failure payload.
    redact = None

_MAX_CONTEXT_LINES = 3
_MAX_CONTEXT_CHARS = 1200
_MAX_INPUT_CHARS = 65536
_ERROR_KEYWORDS = ("ERROR", "FAIL", "WARNING", "EXCEPTION", "TRACEBACK", "EXIT CODE")
_WITHHELD = "[failure context withheld: secret-redaction policy unavailable]"


def _extract_compact_context(error: object) -> str:
    if not isinstance(error, str):
        return "[failure context withheld: invalid error payload]"

    bounded_error = error[:_MAX_INPUT_CHARS]
    if redact is None:
        return _WITHHELD
    try:
        masked, count = redact(bounded_error)
    except Exception:
        return _WITHHELD

    lines = masked.splitlines()
    important = [
        line for line in lines
        if any(keyword in line.upper() for keyword in _ERROR_KEYWORDS)
    ]
    kept = (important or lines)[:_MAX_CONTEXT_LINES]
    context = "\n".join(kept)
    if len(error) > _MAX_INPUT_CHARS:
        context += "\n[failure context truncated before processing]"
    if count:
        context += f"\n[failure context redacted: {count} secret value(s) masked]"
    context += "\n[native failure record cannot be replaced — compact context only]"
    return context[:_MAX_CONTEXT_CHARS]


def transform(payload: object) -> dict:
    if not isinstance(payload, dict):
        error: object = None
    else:
        error = payload.get("error", "")
    context = _extract_compact_context(error)
    return {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUseFailure",
            "additionalContext": context,
        }
    }


if __name__ == "__main__":
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except (json.JSONDecodeError, ValueError):
        payload = None
    print(json.dumps(transform(payload)))
