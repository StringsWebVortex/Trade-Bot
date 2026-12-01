#!/usr/bin/env bash
# PostToolUse hook: lint the exact content submitted through the GitHub MCP write route.
set -u
PROJECT="$(printenv CLAUDE_PROJECT_DIR 2>/dev/null || true)"
[ -n "$PROJECT" ] || PROJECT="$(pwd)"
FRONTEND="$PROJECT/frontend"
input="$(cat)"

metadata="$(printf '%s' "$input" | python3 -c '
import json, sys
try:
    event = json.load(sys.stdin)
    tool_input = event.get("tool_input") or {}
    path = tool_input.get("path") or tool_input.get("file_path") or ""
    content = tool_input.get("content")
    print(json.dumps({"path": path, "content": content}))
except Exception:
    print("{}")
' 2>/dev/null)"

file="$(printf '%s' "$metadata" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("path", ""))' 2>/dev/null)"
has_content="$(printf '%s' "$metadata" | python3 -c 'import json,sys; print(isinstance(json.load(sys.stdin).get("content"), str))' 2>/dev/null)"
[ -n "$file" ] || exit 2
case "$file" in
  /*|.|..|../*|*/../*|*/..)
    printf 'Lint refused unsafe repository path: %s\n' "$file" >&2
    exit 2
    ;;
esac
case "$file" in
  ./*) file="$(printf '%s' "$file" | cut -c3-)" ;;
esac
[ "$has_content" = "True" ] || {
  printf 'Lint could not verify the full content for %s\n' "$file" >&2
  exit 2
}

content_file="$(mktemp)"
trap 'rm -f "$content_file"' EXIT
printf '%s' "$metadata" | python3 -c '
import json, sys
value = json.load(sys.stdin).get("content")
if not isinstance(value, str):
    raise SystemExit(2)
sys.stdout.write(value)
' > "$content_file"

out=""
rc=0
case "$file" in
  *.py)
    if command -v ruff >/dev/null 2>&1; then
      out="$(ruff check --quiet --output-format=concise --stdin-filename "$file" - < "$content_file" 2>&1)" || rc=$?
    fi
    ;;
  *.js|*.jsx|*.ts|*.tsx)
    if [ -d "$FRONTEND/node_modules" ]; then
      relative="$file"
      case "$relative" in frontend/*) relative="$(printf '%s' "$relative" | cut -c10-)" ;; esac
      out="$(cd "$FRONTEND" && npx --no-install eslint --quiet --stdin --stdin-filename "$relative" < "$content_file" 2>&1)" || rc=$?
    fi
    ;;
esac

if [ "$rc" -ne 0 ]; then
  printf 'Lint failed for %s:\n%s\n' "$file" "$(printf '%s' "$out" | head -n 20)" >&2
  exit 2
fi
exit 0
