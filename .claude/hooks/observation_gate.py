"""PostToolUse observation boundary: bound output and retain fetched-file write evidence."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
try:
    import _gh_contract as ghc
except Exception:  # observation must still compact safely if write evidence is unavailable
    ghc = None

_CONFIG_PATH = ROOT / "config" / "observation_boundary.json"


def _load_limits() -> dict[str, Any]:
    try:
        config = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        return config.get("limits", {}) if isinstance(config, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


_LIMITS = _load_limits()
_MAX_SOURCE_LINES = min(80, int(_LIMITS.get("max_source_lines", 80)))
_MAX_SUCCESS_LINES = min(80, int(_LIMITS.get("max_success_lines", 80)))
_MAX_SEARCH_ITEMS = min(40, int(_LIMITS.get("max_search_items", 40)))
_MAX_LIST_ITEMS = min(40, int(_LIMITS.get("max_list_items", 40)))
_MAX_SOURCE_CHARS = min(6000, int(_LIMITS.get("max_source_chars", 6000)))
_MAX_DIFF_LINES = min(120, int(_LIMITS.get("max_diff_lines", 120)))
_MAX_DIFF_CHARS = min(10000, int(_LIMITS.get("max_diff_chars", 10000)))
_MAX_SEARCH_CHARS = min(6000, int(_LIMITS.get("max_search_chars", 6000)))
_MAX_SUCCESS_CHARS = min(6000, int(_LIMITS.get("max_success_chars", 6000)))
_MAX_ERROR_LINES = 3
_PRFAIL_RE = re.compile(r"^\s*\./scripts/prfail\s+--pr\s+[1-9][0-9]*\s*$")
_ERROR_KEYWORDS = ("ERROR", "FAIL", "Warning", "Exception", "Traceback", "Error")


def tool_name(event: dict[str, Any]) -> str:
    return str(event.get("tool_name", ""))


def _is_prfail_command(tool_input: dict | None) -> bool:
    return bool(tool_input and _PRFAIL_RE.fullmatch(str(tool_input.get("command", ""))))


def _extract_important_lines(lines: list[str]) -> list[str]:
    return [line for line in lines if any(keyword in line for keyword in _ERROR_KEYWORDS)]


def _bounded(text: str, *, max_lines: int, max_chars: int, label: str) -> str:
    lines = text.splitlines()
    if len(lines) <= max_lines and len(text) <= max_chars:
        return text
    errors = _extract_important_lines(lines)
    if errors:
        kept = errors[:_MAX_ERROR_LINES]
    else:
        kept = lines[:max_lines]
    result = "\n".join(kept)
    suffix = f"\n[{label}: {len(lines)} lines, {len(text)} chars; output bounded]"
    return (result[:max(0, max_chars - len(suffix))] + suffix)[:max_chars]


def _compact_long_text(text: str, label: str = "observation compacted") -> str:
    if len(text.splitlines()) <= _MAX_SUCCESS_LINES and len(text) <= _MAX_SUCCESS_CHARS:
        return text
    return _bounded(text, max_lines=_MAX_SUCCESS_LINES, max_chars=_MAX_SUCCESS_CHARS, label=label)


def _compact_bash_stdout(stdout: str, is_prfail: bool) -> str:
    if not stdout or is_prfail:
        return stdout
    lines = stdout.splitlines()
    errors = _extract_important_lines(lines)
    if len(lines) <= _MAX_SUCCESS_LINES and len(stdout) <= _MAX_SUCCESS_CHARS and len(errors) <= _MAX_ERROR_LINES:
        return stdout
    if errors:
        kept = errors[:_MAX_ERROR_LINES]
        note = f"[observation compacted: {len(lines)} lines, {len(errors)} errors; showing first {len(kept)}]"
        return "\n".join(kept + [note])
    tail = next((line for line in reversed(lines) if line.strip()), "")
    return f"{tail}\n[observation compacted: {len(lines)} lines total]" if tail else ""


def _compact_search_output(raw: str) -> str:
    lines = raw.splitlines()
    if len(lines) <= _MAX_SEARCH_ITEMS and len(raw) <= _MAX_SEARCH_CHARS:
        return raw
    seen: dict[str, str] = {}
    for line in lines:
        match = re.match(r"^([^:]+\.py):", line)
        if match:
            seen.setdefault(match.group(1), line)
    kept = list(seen.values())[:_MAX_SEARCH_ITEMS]
    if not kept:
        kept = lines[:_MAX_SEARCH_ITEMS]
    note = f"[search compacted: {len(lines)} matches across {len(seen)} files; {max(0, len(lines)-len(kept))} lines omitted]"
    return ("\n".join(kept) + "\n" + note)[:_MAX_SEARCH_CHARS]


def _compact_glob_output(raw: str) -> str:
    lines = [line for line in raw.splitlines() if line.strip()]
    if len(lines) <= _MAX_LIST_ITEMS:
        return raw
    dirs: dict[str, list[str]] = {}
    for line in lines:
        parts = line.split("/")
        directory = "/".join(parts[:2]) if len(parts) > 2 else (parts[0] if len(parts) > 1 else ".")
        dirs.setdefault(directory, []).append(line)
    result = [f"[{len(lines)} entries across {len(dirs)} directories]"]
    for directory, files in sorted(dirs.items()):
        result.append(f"{directory}/ ({len(files)} files)")
        result.extend(f"  {item}" for item in files[:2])
        if len(files) > 2:
            result.append(f"  ... {len(files) - 2} more")
    result.append("[Use a narrower search query to see specific files]")
    return "\n".join(result)


def _compact_content_list(items: list) -> list:
    result = []
    for item in items:
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
            original = item["text"]
            compacted = _compact_long_text(original)
            if compacted != original:
                item = {**item, "text": compacted}
        result.append(item)
    return result


def _compact_mcp_dict(response: dict) -> dict:
    result = dict(response)
    for key, value in response.items():
        if isinstance(value, str):
            result[key] = _compact_long_text(value)
        elif isinstance(value, list):
            result[key] = _compact_content_list(value)
    return result


def _git_diff_for_path(path: str) -> str:
    candidate = Path(path)
    if candidate.is_absolute():
        try:
            relative = candidate.resolve().relative_to(ROOT).as_posix()
        except ValueError:
            return ""
    else:
        relative = candidate.as_posix()
    if not relative or ".." in Path(relative).parts:
        return ""
    try:
        result = subprocess.run(
            ["git", "diff", "--no-ext-diff", "--unified=3", "--", relative],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def _response_file_payload(response: Any) -> tuple[str | None, str]:
    """Extract a file body and blob SHA from common GitHub MCP response shapes."""
    if isinstance(response, dict):
        file_data = response.get("file")
        nested_sha = file_data.get("sha", "") if isinstance(file_data, dict) else ""
        sha = str(response.get("sha") or nested_sha or "")
        for key in ("content", "body", "text"):
            value = response.get(key)
            if isinstance(value, str):
                try:
                    decoded = json.loads(value)
                except (json.JSONDecodeError, TypeError):
                    return value, sha
                if isinstance(decoded, dict) and "sha" in decoded and any(
                    name in decoded for name in ("content", "body", "text")
                ):
                    body, decoded_sha = _response_file_payload(decoded)
                    return body, decoded_sha or str(decoded["sha"])
                return value, sha
            if isinstance(value, list):
                for block in value:
                    if isinstance(block, dict) and isinstance(block.get("text"), str):
                        text_value = block["text"]
                        try:
                            decoded = json.loads(text_value)
                        except (json.JSONDecodeError, TypeError):
                            return text_value, sha
                        if isinstance(decoded, dict) and "sha" in decoded and any(
                            name in decoded for name in ("content", "body", "text")
                        ):
                            body, decoded_sha = _response_file_payload(decoded)
                            return body, decoded_sha or str(decoded["sha"])
                        return text_value, sha
        if isinstance(file_data, dict):
            return _response_file_payload(file_data)
    if isinstance(response, list):
        for block in response:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                return _response_file_payload({"content": block["text"]})
    return None, ""


def _store_fetched_github_file(event: dict[str, Any]) -> str | None:
    """Persist the full fetched blob, then expose only the one-shot requested block."""
    if ghc is None:
        return None
    name = tool_name(event).lower()
    if not name.endswith("get_file_contents"):
        return None
    tool_input = event.get("tool_input") or {}
    response = event.get("tool_response")
    if not isinstance(tool_input, dict):
        return "[read target unavailable; raw file output withheld]"
    path = str(tool_input.get("path") or "").replace("\\", "/")
    if path.startswith("./"):
        path = path[2:]
    branch = str(tool_input.get("ref") or tool_input.get("branch") or "")
    if not path or Path(path).is_absolute() or ".." in Path(path).parts or not branch:
        return "[read path/ref invalid; raw file output withheld]"
    try:
        target_store = ghc.ReadTargetStore(ROOT / ".claude" / ".hook-state" / "read_targets")
        target = target_store.pop(path, branch)
    except Exception:
        return "[read-target handoff could not be verified; raw file output withheld]"
    if not isinstance(target, dict) or len(target) != 1:
        return "[bounded read target missing; raw file output withheld]"
    body, sha = _response_file_payload(response)
    if body is None:
        return "[read body could not be verified; raw file output withheld]"
    if not sha:
        return "[fetched-file response has no blob SHA; raw file output withheld]"
    block, problem = ghc.slice_to_target(body, target)
    if problem:
        return f"[bounded read refused: {problem}; raw file output withheld]"
    try:
        store = ghc.BlobStore(ROOT / ".claude" / ".hook-state" / "gh_blobs")
        store.put(path, branch, body, sha=sha)
    except Exception:
        return "[fetched-file evidence could not be stored; raw file output withheld]"
    return _bounded(
        block,
        max_lines=_MAX_SOURCE_LINES,
        max_chars=_MAX_SOURCE_CHARS,
        label="bounded GitHub read compacted",
    )


def transform(event: dict) -> dict:
    """Compact every tool observation and record SHA-bound file reads."""
    name = tool_name(event)
    tool_input = event.get("tool_input") or {}
    response = event.get("tool_response")
    targeted_read = _store_fetched_github_file(event)
    if targeted_read is not None:
        return _wrap(targeted_read)

    if name == "Read" and isinstance(response, str):
        path = tool_input.get("file_path") if isinstance(tool_input, dict) else None
        if isinstance(path, str):
            diff = _git_diff_for_path(path)
            if diff:
                return _wrap("diff-first\n" + _bounded(diff, max_lines=_MAX_DIFF_LINES, max_chars=_MAX_DIFF_CHARS, label="diff-first observation compacted"))
        return _wrap(_bounded(response, max_lines=_MAX_SOURCE_LINES, max_chars=_MAX_SOURCE_CHARS, label="source observation compacted"))

    if name == "Bash" and isinstance(response, dict):
        updated = dict(response)
        updated["stdout"] = _compact_bash_stdout(str(response.get("stdout", "")), _is_prfail_command(tool_input))
        updated["stderr"] = _compact_long_text(str(response.get("stderr", "")))
        return _wrap(updated)

    if name == "Grep" and isinstance(response, str):
        return _wrap(_compact_search_output(response))

    if name == "Glob" and isinstance(response, str):
        return _wrap(_compact_glob_output(response))

    if name.startswith("mcp__") and isinstance(response, dict):
        return _wrap(_compact_mcp_dict(response))
    if name.startswith("mcp__") and isinstance(response, list):
        return _wrap(_compact_content_list(response))
    return _wrap(response)


def _wrap(output: Any) -> dict:
    return {"hookSpecificOutput": {"updatedToolOutput": output}}


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            raise ValueError("PostToolUse payload must be an object")
        result = transform(payload)
    except Exception as exc:
        result = _wrap(f"[observation withheld: boundary processing failed ({type(exc).__name__})]")
    sys.stdout.write(json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
