# Contributing

## Automated-agent contract

Claude Code agents must follow CLAUDE.md and the active .claude/settings.json policy. Agents use scoped GitHub MCP reads/search, Task-based specialist delegation, feature-branch SHA-bound writes, and the central PR verdict route. They do not run local tests, lint, types, builds, audit scripts, index scripts, arbitrary shell, or raw Actions diagnostics. Agents never merge, enable auto-merge, or close pull requests.

## Human-maintainer workflow

### 1. Establish a baseline

Human contributors may run the local audit:

```bash
bash scripts/audit.sh
```

Output lands in audit/*.txt (git-ignored). Provide relevant summaries and the specific module to the auditor agent.

### 2. Use specialist agents

| Agent | When |
|---|---|
| context-gatherer | Collect the minimum context for a task |
| explorer | Map a feature or flow |
| auditor | Review one module or a change set |
| fixer | Apply approved findings |
| async-security-reviewer | Review auth, DB, background tasks, and API boundaries |
| editor | Apply a defined set of edits |
| debugger | Diagnose a specific CI failure |
| test-runner | Retrieve the concise CI verdict |
| reviewer | Independently review the completed change |

Invoke agents through Claude Code Task orchestration. Agent tool permissions are narrower than the human-maintainer toolset.

### 3. Hook and QE enforcement

The active root settings register PreToolUse, PostToolUse, PostToolUseFailure, SessionStart, PreCompact, and Stop hooks. File edits trigger per-file lint and the blocking QE gate. Do not disable or bypass these controls.

### 4. Pull-request workflow

- No direct commits to main.
- Open a pull request for each change.
- CI must pass before a human merges.
- Merge and auto-merge activation are human-only actions.
- Preserve review history and do not force-push shared branches.

### 5. Human toolchain

Human maintainers may install Python 3.11, uv, ruff, mypy, pytest, bandit, vulture, and frontend dependencies with npm ci. Automated agents must use the CI-only verification contract instead.
