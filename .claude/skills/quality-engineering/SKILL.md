---
name: quality-engineering
description: Use for changes to source behavior in src/, workflows, requirements, regression evidence, quality registry entries, and scaffold policy.
---

# Quality Engineering

The active QE configuration is qe.config.json. The blocking gate set includes:

- gate-scaffold-contract: validates the active Claude settings, nine specialist agents, hook lifecycle, tool inventory, protected control-plane paths, and CI workflow contract.
- gate-registry-evidence: validates registry schema, unique IDs, safe test references, dependency references, and dependency cycles.
- gate-registry-collision: advisory check for conflicting new IDs across repository refs.

## Agent workflow

- Do not run local test, lint, type, build, audit, or QE commands from the agent shell.
- The PostToolUse hooks lint the exact content submitted through the GitHub MCP write route and verify the returned commit SHA. The required CI workflow executes qe_gate.py --json against the actual pushed branch.
- GitHub Actions is authoritative for tests, coverage, lint, type checks, architecture, security, and frontend build/test.
- Retrieve only the central CI verdict with ./scripts/prfail --pr N. Raw workflow logs, artifacts, check runs, and status records are not an agent-readable route.
- All source changes use a feature branch, fetched file SHA, and bounded GitHub delta write. Never write to main or protected control-plane paths.

## Change-plan contract

For a defect fix or production-behavior change, record the change class, summary, requirement references, decisive tests, failure mode, and optional blast-radius/rollback details in a Draft 7 JSON plan. The plan schema is schemas/change_plan.schema.json.

The qe_gate.py --plan command is a human-maintainer validation command; automated agents do not execute it locally. The agent must still preserve the plan contract and include the plan in the reviewable change when the task requires one.

A defect_fix plan must reference a new REG- requirement. Do not claim verification merely because a test is named: a registry item becomes verified only after the decisive test has passed in CI.

## Registry evidence audit

The gate-registry-evidence runner validates registry schema, unique IDs, safe and existing test paths, dependency references, and dependency cycles. A passing audit proves references resolve; it does not prove the tests executed or passed. CI execution evidence remains authoritative.

## Human-maintainer commands

Human maintainers may run qe_gate.py --list, qe_gate.py --plan PATH, qe_gate.py --only ID, and qe_gate.py --json in a trusted local checkout. These commands are not permitted through the automated agent shell boundary.
