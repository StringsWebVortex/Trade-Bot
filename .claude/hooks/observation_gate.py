"""PostToolUse boundary: diff-first, bounded, redacted, replaceable observations."""

from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
_HOOKS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_HOOKS_DIR))

import _gh_contract as ghc  # noqa: E402

try:
    from common.command_schema import redact

    _REDACTION_AVAILABLE = True
except Exception:
    _REDACTION_AVAILABLE = False

_CONFIG_PATH = ROOT / "config" / "observation_boundary.json"


def _load_limits() -> dict:
    try:
        value = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    limits = value.get("limits", {}) if isinstance(value, dict) else {}
    if not isinstance(limits, dict):
        return {}
    result = dict(limits)
    result["max_read_lines"] = value.get("max_read_lines", 80)
    result["mcp_read_tool_patterns"] = value.get("mcp_read_tool_patterns", [])
    return result


_LIMITS = _load_limits()


def _bounded_limit(name: str, default: int, ceiling: int) -> int:
    value = _LIMITS.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return default
    return min(value, ceiling)


_MAX_SOURCE_LINES = min(
    _bounded_limit("max_source_lines", 80, 80),
    _bounded_limit("max_read_lines", 80, 80),
)
_MAX_SUCCESS_LINES = _bounded_limit("max_success_lines", 80, 80)
_MAX_DIFF_LINES = _bounded_limit("max_diff_lines", 120, 120)
_MAX_SEARCH_ITEMS = _bounded_limit("max_search_items", 40, 40)
_MAX_LIST_ITEMS = _bounded_limit("max_list_items", 40, 40)
_MAX_SUCCESS_CHARS = _bounded_limit("max_success_chars", 6000, 6000)
_MAX_SOURCE_CHARS = _bounded_limit("max_source_chars", 6000, 6000)
_MAX_DIFF_CHARS = _bounded_limit("max_diff_chars", 10000, 10000)
_MAX_SEARCH_CHARS = _bounded_limit("max_search_chars", 6000, 6000)
_DEFAULT_MCP_READ_PATTERNS = ("get_file_contents$", "search_code$")
_raw_mcp_patterns = _LIMITS.get("mcp_read_tool_patterns", _DEFAULT_MCP_READ_PATTERNS)
if (
    not isinstance(_raw_mcp_patterns, (list, tuple))
    or not _raw_mcp_patterns
    or any(not isinstance(pattern, str) or not pattern for pattern in _raw_mcp_patterns)
):
    _raw_mcp_patterns = _DEFAULT_MCP_READ_PATTERNS
try:
    _MCP_READ_TOOL_PATTERNS = tuple(re.compile(pattern) for pattern in _raw_mcp_patterns)
except re.error:
    _MCP_READ_TOOL_PATTERNS = tuple(re.compile(pattern) for pattern in _DEFAULT_MCP_READ_PATTERNS)
_MAX_ERROR_LINES = 3


def _matches_mcp_read_tool(name: str) -> bool:
    return any(pattern.search(name.lower()) for pattern in _MCP_READ_TOOL_PATTERNS)


_PRFAIL_RE = re.compile(r"^\s*\./scripts/prfail\s+--pr\s+[1-9][0-9]*\s*$")
_ERROR_KEYWORDS = ("ERROR", "FAIL", "Warning", "Exception", "Traceback", "Error")


def tool_name(event: dict) -> str:
    return str(event.get("tool_name", ""))


def _git_diff_for_path(path: str) -> str:
    target = Path(path)
    try:
        target = (target if target.is_absolute() else ROOT / target).resolve().relative_to(ROOT)
    except ValueError:
        raise ValueError("source path is outside the repository") from None
    result = subprocess.run(
        ["git", "diff", "--no-ext-diff", "--", target.as_posix()],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode:
        raise RuntimeError("source diff inspection failed")
    return result.stdout


def _redact_text(value: str) -> str:
    if not _REDACTION_AVAILABLE:
        raise RuntimeError("secret-redaction policy is unavailable")
    masked, count = redact(value)
    if count:
        masked += f"\n[observation redacted: {count} secret value(s) masked]"
    return masked


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact_value(item) for key, item in value.items()}
    return value


def _is_prfail_command(tool_input: dict | None) -> bool:
    if not isinstance(tool_input, dict):
        return False
    return bool(_PRFAIL_RE.fullmatch(str(tool_input.get("command", ""))))


def _extract_important_lines(lines: list[str]) -> list[str]:
    return [line for line in lines if any(keyword in line for keyword in _ERROR_KEYWORDS)]


def _cap_chars(text: str, max_chars: int, label: str) -> str:
    if len(text) <= max_chars:
        return text
    suffix = f"\n[{label}: truncated to {max_chars} characters]"
    if max_chars <= len(suffix):
        return text[:max_chars]
    return text[: max_chars - len(suffix)] + suffix


def _compact_prefix_text(text: str, max_lines: int, max_chars: int, label: str) -> str:
    lines = text.splitlines()
    if len(lines) > max_lines:
        kept = lines[:max_lines]
        kept.append(f"[{label}: {len(lines) - max_lines} lines omitted]")
        text = "\\n".join(kept)
    return _cap_chars(text, max_chars, label)


def _compact_long_text(
    text: str,
    label: str = "observation compacted",
    *,
    max_lines: int = _MAX_SUCCESS_LINES,
    max_chars: int = _MAX_SUCCESS_CHARS,
) -> str:
    lines = text.splitlines()
    compacted = text
    if len(lines) > max_lines:
        errors = _extract_important_lines(lines)
        if errors:
            kept = errors[:_MAX_ERROR_LINES]
            compacted = "\n".join(
                kept + [f"[{label}: {len(lines)} lines; showing {len(kept)} error/warning lines]"]
            )
        else:
            tail = next((line for line in reversed(lines) if line.strip()), "")
            suffix = f"[{label}: {len(lines)} lines]"
            compacted = f"{tail}\n{suffix}" if tail else suffix
    return _cap_chars(compacted, max_chars, label)


def _compact_bash_stdout(stdout: str, is_prfail: bool) -> str:
    if not stdout:
        return stdout
    if is_prfail:
        return _cap_chars(stdout, _MAX_SUCCESS_CHARS, "CI report compacted")
    lines = stdout.splitlines()
    errors = _extract_important_lines(lines)
    if len(errors) > _MAX_ERROR_LINES:
        kept = errors[:_MAX_ERROR_LINES]
        compacted = "\n".join(
            kept
            + [
                f"[observation compacted: {len(lines)} lines, {len(errors)} errors; showing first {_MAX_ERROR_LINES}]"
            ]
        )
    elif len(lines) <= _MAX_SUCCESS_LINES:
        compacted = stdout
    elif errors:
        kept = errors[:_MAX_ERROR_LINES]
        compacted = "\n".join(
            kept
            + [
                f"[observation compacted: {len(lines)} lines total, showing {len(kept)} error lines]"
            ]
        )
    else:
        tail = next((line for line in reversed(lines) if line.strip()), "")
        compacted = (
            f"{tail}\n[observation compacted: {len(lines)} lines total]"
            if tail
            else f"[observation compacted: {len(lines)} lines total]"
        )
    return _cap_chars(compacted, _MAX_SUCCESS_CHARS, "command output compacted")


def _compact_search_value(value: Any) -> tuple[Any, bool]:
    """Bound every list and text field in a structured GitHub code-search response."""
    if isinstance(value, list):
        truncated = len(value) > _MAX_SEARCH_ITEMS
        compacted = []
        for item in value[:_MAX_SEARCH_ITEMS]:
            child, child_truncated = _compact_search_value(item)
            compacted.append(child)
            truncated = truncated or child_truncated
        return compacted, truncated
    if isinstance(value, dict):
        compacted: dict[str, Any] = {}
        truncated = False
        for key, item in value.items():
            compacted[key], child_truncated = _compact_search_value(item)
            truncated = truncated or child_truncated
        return compacted, truncated
    if isinstance(value, str):
        compacted = _compact_long_text(
            value, "search observation compacted", max_chars=_MAX_SEARCH_CHARS
        )
        return compacted, compacted != value
    return value, False


def _compact_search_output(raw: str) -> str:
    lines = raw.splitlines()
    if len(lines) <= _MAX_SEARCH_ITEMS:
        return _cap_chars(raw, _MAX_SEARCH_CHARS, "search observation compacted")
    seen: dict[str, str] = {}
    for line in lines:
        match = re.match(r"^([^:]+\\.py):", line)
        if match:
            seen.setdefault(match.group(1), line)
    kept = list(seen.values())[:_MAX_SEARCH_ITEMS]
    result = "\n".join(kept)
    if len(lines) > len(kept):
        result += f"\n[search compacted: {len(lines)} matches across {len(seen)} files; {len(lines) - len(kept)} lines omitted]"
    return _cap_chars(result, _MAX_SEARCH_CHARS, "search observation compacted")


def _compact_glob_output(raw: str) -> str:
    lines = [line for line in raw.splitlines() if line.strip()]
    if len(lines) <= _MAX_LIST_ITEMS:
        return _cap_chars(raw, _MAX_SUCCESS_CHARS, "list observation compacted")
    directories: dict[str, list[str]] = {}
    for line in lines:
        parts = line.split("/")
        directory = "/".join(parts[:2]) if len(parts) > 2 else (parts[0] if len(parts) > 1 else ".")
        directories.setdefault(directory, []).append(line)
    output = [f"[{len(lines)} entries across {len(directories)} directories]"]
    for directory, files in sorted(directories.items()):
        output.append(f"{directory}/ ({len(files)} files)")
        output.extend(f"  {path}" for path in files[:2])
        if len(files) > 2:
            output.append(f"  ... {len(files) - 2} more")
    output.append("[Use a narrower search query to see specific files]")
    return _cap_chars("\n".join(output), _MAX_SUCCESS_CHARS, "list observation compacted")


def _compact_value(value: Any) -> Any:
    if isinstance(value, str):
        return _compact_long_text(value)
    if isinstance(value, list):
        result = []
        for item in value:
            if isinstance(item, dict) and item.get("type") == "text":
                result.append({**item, "text": _compact_long_text(str(item.get("text", "")))})
            else:
                result.append(_compact_value(item))
        return result
    if isinstance(value, dict):
        return {key: _compact_value(item) for key, item in value.items()}
    return value


def _compact_content_list(items: list) -> list:
    return _compact_value(items)


def _compact_mcp_dict(response: dict) -> dict:
    compacted = _compact_value(response)
    return compacted if isinstance(compacted, dict) else {}


def _extract_file_body(response: Any) -> tuple[str | None, str, str]:
    """Extract text and the Git blob SHA from GitHub MCP legacy or 2026-07-28 results."""
    sha = ""
    encoding = ""
    blocks: Any = None
    content: Any = response

    if isinstance(response, dict):
        sha = str(response.get("sha") or response.get("blob_sha") or "")
        encoding = str(response.get("encoding") or "")
        structured = response.get("structuredContent")
        if isinstance(structured, dict) and isinstance(structured.get("content"), list):
            blocks = structured["content"]
        elif isinstance(response.get("content"), list):
            blocks = response["content"]
        else:
            for key in ("content", "body", "text"):
                if key in response:
                    content = response[key]
                    break
    elif isinstance(response, list):
        blocks = response

    if isinstance(blocks, list):
        body: str | None = None
        for item in blocks:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind == "text":
                text = item.get("text")
                if isinstance(text, str):
                    match = re.search(r"\bSHA:\s*([0-9a-f]{40})\b", text, re.IGNORECASE)
                    if match and not sha:
                        sha = match.group(1)
                    if (
                        body is None
                        and not match
                        and not text.lower().startswith("successfully downloaded")
                    ):
                        body = text
            elif kind == "resource":
                resource = item.get("resource")
                if isinstance(resource, dict) and isinstance(resource.get("text"), str):
                    body = resource["text"]
                    encoding = ""
                    break
        return body, sha, encoding

    if isinstance(content, list):
        return _extract_file_body(content)
    if not isinstance(content, str):
        return None, sha, encoding
    if encoding.lower() == "base64":
        try:
            content = base64.b64decode(content, validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None, sha, encoding
    return content, sha, encoding


def _replace_content_blocks(blocks: list, body: str) -> list:
    """Replace embedded file text while preserving MCP status and resource metadata."""
    result = []
    replaced = False
    for item in blocks:
        if not isinstance(item, dict):
            result.append(item)
            continue
        if item.get("type") == "resource" and isinstance(item.get("resource"), dict):
            resource = item["resource"]
            if isinstance(resource.get("text"), str) and not replaced:
                result.append({**item, "resource": {**resource, "text": body}})
                replaced = True
                continue
        if item.get("type") == "text":
            text = item.get("text")
            is_status = isinstance(text, str) and (
                "successfully downloaded" in text.lower()
                or re.search(r"\bSHA:\s*[0-9a-f]{40}\b", text, re.IGNORECASE)
            )
            if not replaced and isinstance(text, str) and not is_status:
                result.append({**item, "text": body})
                replaced = True
                continue
        result.append(item)
    if not replaced:
        result.append({"type": "text", "text": body})
    return result


def _replace_file_body(response: Any, body: str) -> Any:
    """Return a Claude-compatible MCP content-block array with only the bounded text."""
    if isinstance(response, dict):
        structured = response.get("structuredContent")
        if isinstance(structured, dict) and isinstance(structured.get("content"), list):
            return _replace_content_blocks(structured["content"], body)
        content = response.get("content")
        if isinstance(content, list):
            return _replace_content_blocks(content, body)
        if (
            isinstance(content, str)
            or isinstance(response.get("body"), str)
            or isinstance(response.get("text"), str)
        ):
            return body
        return [{"type": "text", "text": body}]
    if isinstance(response, list):
        return _replace_content_blocks(response, body)
    return body


def _bounded_github_read(event: dict, response: Any) -> dict:
    tool_input = event.get("tool_input") or {}
    path = tool_input.get("path", "")
    branch = str(tool_input.get("ref") or tool_input.get("branch") or "main")
    supplied_target = {
        key: tool_input[key] for key in ("tb_lines", "tb_anchor") if key in tool_input
    }
    stored_target = (
        ghc.ReadTargetStore(ROOT / ".claude" / ".hook-state" / "gh_targets").pop(path, branch)
        if isinstance(path, str) and path
        else None
    )
    if supplied_target and stored_target and supplied_target != stored_target:
        return _wrap(
            [
                {
                    "type": "text",
                    "text": "bounded GitHub file read withheld: conflicting read targets",
                }
            ],
            additional_context="The bounded-read target changed between permission and observation; raw file content was withheld.",
        )
    target = supplied_target or stored_target or {}
    body, sha, _encoding = _extract_file_body(response)
    if not isinstance(path, str) or not path or body is None or len(target) != 1:
        return _wrap(
            [
                {
                    "type": "text",
                    "text": "bounded GitHub file read withheld: target or file metadata missing",
                }
            ],
            additional_context="The bounded-read contract could not be applied; raw file content was withheld.",
        )
    if sha:
        ghc.BlobStore(ROOT / ".claude" / ".hook-state" / "gh_blobs").put(path, branch, body, sha)
    sliced, error = ghc.slice_to_target(body, target)
    if error:
        return _wrap(
            [{"type": "text", "text": f"bounded GitHub file read withheld: {error}"}],
            additional_context="The bounded-read target was ambiguous or invalid; raw file content was withheld.",
        )
    redacted = _redact_text(sliced)
    compacted = _compact_prefix_text(
        redacted, _MAX_SOURCE_LINES, _MAX_SOURCE_CHARS, "source observation compacted"
    )
    return _wrap(
        _replace_file_body(response, compacted),
        additional_context=f"Bounded GitHub read: {path} on {branch}; full response withheld.",
    )


def _wrap(output: Any, *, additional_context: str | None = None) -> dict:
    specific: dict[str, Any] = {"hookEventName": "PostToolUse", "updatedToolOutput": output}
    if additional_context:
        specific["additionalContext"] = additional_context
    return {"hookSpecificOutput": specific}


def transform(event: dict) -> dict:
    name = tool_name(event)
    tool_input = event.get("tool_input") or {}
    response = event.get("tool_response")

    if name == "Read" and isinstance(response, str):
        path = tool_input.get("file_path")
        if isinstance(path, str) and path.strip():
            diff = _git_diff_for_path(path)
            if diff.strip():
                redacted_diff = _redact_text(
                    "[diff-first: changed source; raw file contents withheld]\n" + diff
                )
                compacted_diff = _compact_prefix_text(
                    redacted_diff, _MAX_DIFF_LINES, _MAX_DIFF_CHARS, "diff observation compacted"
                )
                return _wrap(
                    compacted_diff,
                    additional_context="Changed source was represented by its bounded diff, not a full-file read.",
                )
        redacted_source = _redact_text(response)
        compacted_source = _compact_prefix_text(
            redacted_source, _MAX_SOURCE_LINES, _MAX_SOURCE_CHARS, "source observation compacted"
        )
        return _wrap(compacted_source)

    if name == "Bash" and isinstance(response, dict):
        is_prfail = _is_prfail_command(tool_input)
        updated = dict(response)
        stdout = _redact_text(str(response.get("stdout", "")))
        updated["stdout"] = _compact_bash_stdout(stdout, is_prfail)
        if "stderr" in response:
            stderr = _redact_text(str(response.get("stderr", "")))
            updated["stderr"] = _cap_chars(stderr, _MAX_SUCCESS_CHARS, "command error compacted")
        return _wrap(updated)

    if name == "Grep" and isinstance(response, str):
        return _wrap(_compact_search_output(_redact_text(response)))

    if name == "Glob" and isinstance(response, str):
        return _wrap(_compact_glob_output(_redact_text(response)))

    if _matches_mcp_read_tool(name) and name.lower().endswith("search_code"):
        compacted, truncated = _compact_search_value(_redact_value(response))
        context = (
            f"GitHub code search observations are capped at {_MAX_SEARCH_ITEMS} items "
            f"and {_MAX_SEARCH_CHARS} characters per text field."
        )
        if truncated:
            context += " Additional results or long fields were omitted."
        return _wrap(compacted, additional_context=context)

    if _matches_mcp_read_tool(name) and name.lower().endswith("get_file_contents"):
        return _bounded_github_read(event, response)

    return _wrap(_compact_value(_redact_value(response)))


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            raise ValueError("hook payload must be an object")
        result = transform(payload)
    except Exception as exc:
        withheld = (
            "[observation withheld: boundary processing failed; raw tool output is not exposed]"
        )
        result = _wrap(
            withheld,
            additional_context=f"Observation boundary failed closed ({type(exc).__name__}); raw output was withheld.",
        )
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
