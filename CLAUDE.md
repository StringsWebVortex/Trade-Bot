# Project guide for Claude

Stack: async Python (FastAPI) backend + React (Vite) JavaScript frontend.

## Agent execution contract

- The authoritative runtime policy is .claude/settings.json.
- Use Task to delegate to the nine specialist agents in .claude/agents/.
- Repository reads and searches use only the scoped GitHub MCP tools. Every get_file_contents request must include exactly one tb_lines or tb_anchor target. Every search_code request must set repository_name=StringsWebVortex/Trade-Bot.
- Native Read, Write, Edit, Glob, Grep, LS, web, local Git, and arbitrary shell routes are denied.
- The only Bash exception for verification is the exact command ./scripts/prfail --pr N. The only other shell exception is the report-bound SHA patch applier invoked with its exact supported arguments.
- Writes use mcp__github__create_or_update_file on a named feature branch, after fetching the file body and SHA with ref equal to the exact target branch; use that identical branch value on the write. Use bounded delta patches. Never write to main or to protected control-plane paths.
- PR creation targets main or the explicitly approved active scaffold PR base when stacking a reviewable follow-up. Merges, auto-merge activation, and PR closure are human-only and denied; the agent PR-update route may only update an open PR.
- Do not read raw Actions logs, artifacts, check runs, status records, or arbitrary PR comments. Raw CI diagnostic tool calls are denied; `./scripts/prfail --pr N` is the only route that returns the filtered PR verdict. Workflow dispatch is limited to ci.yml or pyre.yml on main, the active PR559 stack base, or an agent-scaffold feature branch.

## Project layout

- Backend: repository root.
- Frontend: frontend/.
- API boundary: FastAPI routers/schemas <-> React API client. Check both sides when the task touches a contract.

## Working rules

- Keep scope limited to the requested task and its dependencies.
- Read the live index at audit/codebase_index.md first when it is relevant; use bounded GitHub MCP reads, never whole-file dumps.
- Review only the requested change set and its callers/callees.
- Never weaken tests, coverage thresholds, schemas, type checks, architecture rules, or CI policy to obtain a pass.
- Never infer CI success from missing checks or an empty status response.
- Make one logical change per commit. Preserve existing branch and commit history.
- Keep outputs concise and cite file:line evidence.

## Async backend rules

- No blocking calls inside async def (requests, time.sleep, synchronous DB drivers, heavy CPU). Use httpx.AsyncClient, asyncio.to_thread, or async drivers.
- Await every coroutine. Keep references to tasks created with asyncio.create_task.
- Close DB sessions/connections on all error paths and set timeouts on outbound calls.
- Background tasks must handle exceptions and cancellation.

## Frontend rules

- useEffect requires cleanup or AbortController for fetches; guard against stale responses.
- Every request path needs loading and error states.
- API response shapes must match the FastAPI schemas.

## Quality Engineering

- The active QE configuration is .claude/skills/quality-engineering/qe.config.json; the registered gate runner is .claude/skills/quality-engineering/scripts/qe_gate.py.
- The PostToolUse quality hook verifies the exact repository, feature branch, file path, and returned remote commit SHA; it does not execute local quality gates. The required CI workflow runs qe_gate.py --json and all blocking QE gates against the actual remote branch.
- The blocking scaffold-contract gate validates active settings, all specialist agents, hook lifecycle wiring, GitHub tool inventory totality, protected paths, and CI workflow wiring.
- CI remains authoritative for tests, lint, types, coverage, architecture, and frontend build/test results.
- Do not run local pytest, npm, ruff, mypy, build, audit, or index commands from the agent shell.

## Agent roles

- context-gatherer: minimum verified context for a task.
- explorer: feature and data-flow mapping.
- auditor: read-only defect and gap findings.
- reviewer: independent post-change review.
- async-security-reviewer: async, auth, DB, and security review.
- editor: exact approved changes.
- fixer: small approved fixes.
- debugger: CI failure diagnosis and bounded repair.
- test-runner: concise CI verdict only.

All agents must follow the same repository scope, bounded-read, feature-branch, SHA-bound-write, and CI-report contracts.

## Knowledge base

- Layer 1: audit/codebase_index.md, the generated navigation index. Query by bounded reads and scoped code search.
- Layer 2: codebase-analysis-docs/ contains architecture and API references. Use only when Layer 1 does not answer the task.
- The index generator scripts/index.sh is a human-maintainer workflow; agents must not invoke it.

## Hook lifecycle

- PreToolUse (*): fail-closed tool and repository boundary.
- PostToolUse (*): bounded observations, diff-first local source reads, and fetched-file SHA/body evidence.
- PostToolUseFailure (*): compact failure context without replacing the native failure.
- SessionStart (*): active-task recovery summary.
- PreCompact (*): persist and verify a task checkpoint.
- Stop: enforce completion predicates.
- PostToolUse (Bash): task lifecycle bookkeeping.
- PostToolUse (mcp__github__create_or_update_file): per-file lint and remote commit verification.
- CI workflow: qe_gate.py --json executes the blocking QE gates against the pushed branch.

The root .claude/settings.json is the only active Claude settings file. The nested .claude/hooks/settings.json is legacy reference material and is not merged automatically.
