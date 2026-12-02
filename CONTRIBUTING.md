# Contributing to Trade-Bot

## Branch and review policy

- Work on a feature branch created from main.
- Open pull requests against main.
- Do not push directly to main, auto-merge, or merge a pull request.
- Keep changes scoped and preserve unrelated behavior.
- Changes to protected control-plane paths require the designated CODEOWNERS review.

## Agent-assisted workflow

Claude agents are restricted to repository-scoped GitHub MCP operations:

1. context-gatherer or explorer maps the relevant code and dependencies.
2. auditor/reviewer performs read-only correctness, security, and integration review.
3. async-security-reviewer performs a focused async/security review when relevant.
4. editor/fixer applies approved changes through GitHub MCP on the feature branch.
5. test-runner checks the authoritative GitHub Actions result with ./scripts/prfail --pr <PR_NUMBER>.
6. debugger repairs reported CI failures without weakening tests or policies.

Agents must use bounded source reads (tb_lines or tb_anchor), repository-scoped search, and GitHub MCP file writes. Native file tools, arbitrary shell, local test execution, raw CI-log APIs, PR-comment reads, deletes, multi-file pushes, and merges are denied.

## Verification

GitHub Actions is authoritative. Required checks include:

- Backend lint and scaffold/policy validation
- Python test shards and aggregate coverage strictly above 99 percent
- Frontend build and tests
- Quality-engineering change-plan coverage and merged-registry evidence gates
- Architecture and LAW12 validation
- Pyre type analysis
- Security, dependency, container, and workflow-lint checks

Use only ./scripts/prfail --pr <PR_NUMBER> for the bounded CI summary. Do not claim completion while any required check is pending, failed, stale, or unavailable.

## Human local development

The repository retains scripts/check.sh, scripts/audit.sh, .claude/hooks/post_edit_check.sh, tools/kb_sync.py, and scripts/agent_control.py as local developer conveniences. The post-edit helper refreshes the ignored .kb/ cache. The agent-control task store requires a real local Git worktree and is not an execution route for GitHub-MCP-only agents. These tools do not override the GitHub-only policy in config/command_policy.json.

## Quality and policy changes

- Follow the quality-engineering skill and schemas.
- Preserve requirement IDs, evidence history, and traceability.
- Do not weaken tests, hooks, permissions, workflow gates, coverage floors, or architecture baselines to obtain a green run.
- Keep the generated codebase index and documentation aligned with the reviewed branch.
