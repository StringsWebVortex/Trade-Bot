# Trade-Bot — Agent Operating Contract

## Project context

Trade-Bot is a Python 3.11 trading and market-data platform with a React/TypeScript frontend. Python dependencies and tool versions are defined by requirements files and pyproject.toml. The supported runtime is pinned by .python-version.

## Repository and tool boundary

- The authorized repository is StringsWebVortex/Trade-Bot. Never search or write another repository.
- Use only the contracted GitHub MCP tools listed in .claude/settings.json and enforced by .claude/hooks/pre_tool_use.py.
- Read source through mcp__github__get_file_contents with exactly one bounded target: tb_lines or tb_anchor. Use mcp__github__search_code for discovery.
- Write only through mcp__github__create_or_update_file on an explicitly created feature branch from main.
- pull_request_read is restricted to method get. CI logs, artifacts, raw status APIs, PR comments, review bodies, multi-file pushes, deletes, merges, and unknown MCP tools are denied.
- Native Read, Write, Edit, Grep, Glob, Web, and arbitrary Bash are denied. The only Bash route is ./scripts/prfail --pr <PR_NUMBER>; all repository writes use the contracted GitHub MCP routes on a feature branch.
- Never push directly to main and never merge a PR. All pull requests target main.

## Verification contract

- GitHub Actions is the authoritative test, lint, security, type, architecture, and build execution path. Do not run local tests or local check commands.
- Use only ./scripts/prfail --pr <PR_NUMBER> for the bounded CI report. Do not fetch raw workflow logs or artifacts.
- A remote GitHub file write does not modify the local checkout. The quality hook explicitly requires CI verification after each remote write.
- Do not claim success while any required check is pending, failed, stale, or unavailable.
- CI enforces Python coverage strictly above 99 percent and per-file coverage floors.

## Agent workflow

Use the smallest role that fits the task:

1. context-gatherer or explorer — bounded source discovery and dependency map.
2. auditor or reviewer — read-only correctness, security, policy, and integration review.
3. async-security-reviewer — focused async/security pass where relevant.
4. editor or fixer — approved changes on a feature branch through GitHub MCP.
5. test-runner — authoritative PR CI report through prfail.
6. debugger — root-cause and minimal repair of reported CI failures.

Agents must follow their frontmatter tool allowlists. Do not delegate write permissions to read-only reviewers.

## Quality engineering

- Follow .claude/skills/quality-engineering/SKILL.md and its schemas.
- Create plans under docs/quality/change-plans; CI runs .claude/skills/quality-engineering/scripts/qe_gate.py --json and blocks material PR changes without a changed, schema-valid plan.
- The blocking QE gates validate merged registry overlays, traceability, requirement semantics, and cross-branch ID collisions.
- Every material change must have a valid change plan, traceable requirement, implementation evidence, and verification evidence in the quality registry.
- Do not invent test results or mark a requirement complete before CI evidence exists.
- Preserve existing requirement IDs and evidence history. Add new requirements through the documented QE workflow.

## Architecture and protected policy

- The standalone architecture validator is scripts/architecture/validate_arch.py; scripts/arch_gate.sh is its repository entry point.
- Treat config/arch_baseline.json, config/command_policy.json, config/observation_boundary.json, .claude/settings.json, .claude/hooks, src/agent_control, common/command_schema.py, dependency manifests (including requirements-torch.txt), scripts/codex_setup.sh, and workflow definitions as protected control-plane paths.
- Do not weaken a policy, hook, test, baseline, or workflow to make a change pass. Protected-path changes require explicit owner approval.
- The architecture gate and LAW12 regression tests are required CI checks.

## Observation and lifecycle hooks

- PreToolUse is fail-closed and enforces repository identity, tool inventory, branch rules, bounded reads, protected paths, and write budgets.
- PostToolUse replaces tool output with bounded, redacted observations. Changed local source is represented diff-first; GitHub file reads are sliced to the requested target.
- PostToolUseFailure, Stop, PreCompact, SessionStart, and task lifecycle hooks are registered in .claude/settings.json and implemented under .claude/hooks and src/agent_control.
- Hook failures must never expose raw unbounded tool output or silently weaken enforcement.

## Knowledge base

- Use audit/codebase_index.md as navigation context only; it is not authoritative for current CI status.
- Current verification status comes only from the checked PR head and the bounded prfail report.
- Keep generated indexes and knowledge-base artifacts consistent with their documented update workflow.
