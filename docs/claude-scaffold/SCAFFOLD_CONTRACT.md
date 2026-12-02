# Claude agent scaffold contract

This document describes the active, repository-loaded contract. The authoritative settings file is .claude/settings.json; .claude/hooks/settings.json is legacy reference data and is not merged by Claude Code. The scaffold validator is intentionally structural and read-only: it does not execute hook commands. Runtime behavior is verified separately by hook regression tests and the required CI workflow.

## Runtime hook lifecycle

| Event | Matcher | Required behavior |
|---|---|---|
| PreToolUse | * | Fail-closed, repository-scoped GitHub MCP allowlist; unknown/native tools denied |
| PostToolUse | * | Bound and redact observations, apply diff-first source viewing, retain fetched-file SHA/body evidence |
| PostToolUseFailure | * | Add compact failure context without replacing the native failure |
| SessionStart | * | Rebuild the active task recovery summary from disk |
| PreCompact | * | Persist and verify an active-task checkpoint before compaction |
| Stop | none | Block completion while an active task fails its completion predicates |
| PostToolUse | mcp__github__create_or_update_file | Run the post-edit check |
| PostToolUse | mcp__github__create_or_update_file | Verify the remote commit SHA and hand off to CI QE gates |

A hook error or malformed input must not turn an unapproved tool call into an allow decision. The observation boundary has no runtime off switch; the JSON enabled field is documentary.

## GitHub MCP route contract

- The code-owned VERIFIED_SERVER_TOOLS inventory is a literal snapshot, independent of CONTRACTS and DENIED_TOOLS.
- Every inventory entry has exactly one explicit contract or denial. A contract gap, unknown future tool, or unverified namespace is denied.
- All repository operations must identify StringsWebVortex/Trade-Bot; conflicting repository references and unscoped searches are denied.
- CI logs, job data, artifacts, check runs, status records, whole-PR reports, and arbitrary PR-comment bodies are not exposed through alternate routes. Raw CI diagnostic tool calls are intercepted and denied; only `./scripts/prfail --pr N` returns the filtered verdict. The `workflow_run` diagnostics collector must exist on the default branch before GitHub will execute it. It is staged in PR559 and becomes active after PR559 is merged into the default branch; until then, `./scripts/prfail --pr N` correctly returns `wait` when no finalized collector report exists. Workflow dispatch is limited to ci.yml or pyre.yml on main, the active PR559 stack base, or an agent-scaffold feature branch. New scaffold branches may be based only on main, the PR559 stack base, PR565's hardening branch, or PR566's verified-repair branch; follow-up scaffold PRs may target PR565's hardening branch.
- Native file/shell/web capabilities are denied. The only shell exceptions are the exact ./scripts/prfail --pr N report command and the report-bound, SHA-bound patch applier.
- Writes require an explicitly named feature branch, reject protected control-plane paths, require fetched SHA evidence for updates, and use bounded delta patches. No-op, ambiguous, oversized, bulk, multi-file, deletion, merge, and auto-merge activation routes are denied.
- Feature branch creation is restricted by the hook to the configured branch policy. PR creation targets main or the explicitly approved active scaffold PR base when stacking a reviewable follow-up.

## Observation contract

- Native source reads require an explicit limit of 1–80 lines.
- Changed local source is presented diff-first; clean source and search/list output are bounded by hard line and character ceilings.
- Successful MCP observations are compacted without destroying metadata or non-text blocks.
- Failed observation processing withholds raw output instead of passing it through.
- Fetched GitHub file bodies and blob SHAs are recorded by path and ref for the later SHA-bound write route.

## Required repository assets

- CLAUDE.md
- .claude/settings.json
- .claude/agents/ with valid, uniquely named agent definitions
- .claude/hooks/ including the pre-tool, post-tool, failure, post-edit, and QE adapters
- .claude/skills/quality-engineering/ with skill metadata, QE configuration, JSON schemas, gate runner, and registry tooling
- config/observation_boundary.json and config/command_policy.json
- common/command_schema.py
- config/quality_registry.json and its schema

## Quality gates

The blocking CI QE gate set includes the structural scaffold contract and registry evidence audit. The PostToolUse adapters lint the exact submitted content and verify the remote commit SHA. The required CI workflow executes the configured blocking QE gates against the actual pushed branch. The scaffold validator checks settings wiring, agent/skill frontmatter, tool inventory totality, policy permissions, protected paths, and CI wiring without executing hook commands.

The repository CI workflow retains the merge-queue trigger, Python lint, six-shard Python tests, aggregate coverage floor strictly above 99% (99.01%), architecture governance, frontend tests/browser E2E/build, and the all-jobs-green gate. These checks remain authoritative; local test/build/lint execution is not a substitute.

## Human-maintainer invocation

```bash
python scripts/claude/validate_scaffold.py
python .claude/skills/quality-engineering/scripts/qe_gate.py --only gate-scaffold-contract
python .claude/skills/quality-engineering/scripts/qe_gate.py --json
```

These commands are for human maintainers in a trusted checkout; automated agents use the PostToolUse gate and CI report route instead.

Exit codes for the scaffold validator: 0 means the contract passes; 1 means one or more violations; 2 means invocation or repository-root error.

## Explicit non-goals

- The structural validator does not claim runtime effectiveness by registration alone; runtime adapters must remain covered by behavioral tests and CI.
- The Phase 0 baseline records the change-plan schema's known limitations. This scaffold pass does not silently redesign that separate plan contract.

- Does not execute exchange requests, place orders, access production credentials, mutate databases, or change trading behavior.
- Does not claim that a registered hook is effective unless its runtime behavior is covered by tests and CI.
- Does not execute arbitrary shell commands declared in hook settings or QE configuration.
- Does not rewrite, delete, restore, or auto-correct scaffold files.
