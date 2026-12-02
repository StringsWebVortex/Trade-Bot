"""PostToolUseFailure hook: compact error context without replacing the native failure."""
from __future__ import annotations

import json
import sys
from typing import Any

_MAX_CONTEXT_LINES = 3
_MAX_CONTEXT_CHARS = 1200
_MAX_INPUT_CHARS = 12000
_ERROR_KEYWORDS = ("ERROR", "FAIL", "Warning", "Exception", "Traceback", "Error", "Exit code")


def _extract_compact_context(error: str) -> str:
    bounded = error[:_MAX_INPUT_CHARS]
    lines = bounded.splitlines()
    important = [line for line in lines if any(keyword in line for keyword in _ERROR_KEYWORDS)]
    kept = important[:_MAX_CONTEXT_LINES] if important else lines[:_MAX_CONTEXT_LINES]
    context = "\n".join(kept)
    if len(context) > _MAX_CONTEXT_CHARS:
        context = context[:_MAX_CONTEXT_CHARS]
    return context + "\n[native failure record cannot be replaced — compact context only]"


def transform(payload: dict[str, Any]) -> dict[str, Any]:
    error = payload.get("error", "")
    if not isinstance(error, str):
        error = json.dumps(error, ensure_ascii=False, default=str)
    context = _extract_compact_context(error)
    return {"hookSpecificOutput": {"additionalContext": context}}


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            raise ValueError("PostToolUseFailure payload must be an object")
        result = transform(payload)
    except Exception as exc:
        result = {
            "hookSpecificOutput": {
                "additionalContext": (
                    "[native failure record preserved; compact context unavailable "
                    f"({type(exc).__name__})]"
                )
            }
        }
    sys.stdout.write(json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
