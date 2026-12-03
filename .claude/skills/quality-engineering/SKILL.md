---
name: quality-engineering
description: Use when editing src/ files, adding a regression entry to the registry, following the workflow for a defect fix or production behaviour change, or running qe_gate.py to validate a change plan.
---

Quality-engineering skill for the Trade-Bot repository.

## Change-plan contract

Before implementing a defect fix, production-behaviour change, security change, or material tooling change, create a JSON change plan at `docs/quality/change-plans/<change-id>.json` using the GitHub MCP file-write route on the feature branch.

The plan must conform to `schemas/change_plan.schema.json`. It records a bounded summary, change class, requirement references, decisive test paths with `decides` statements, and a concrete failure mode. Add blast-radius and rollback details for operationally relevant changes.

The blocking `gate-change-plans` runner validates every tracked plan and requires a plan file to change whenever a pull request changes material source, policy, workflow, test, build, or tooling files. CI runs `qe_gate.py --json`; the plan is not considered validated until that CI gate passes.

Agents operate through the repository-scoped GitHub MCP contract. Do not run local test, lint, build, or QE commands. Human local workflows may use `qe_gate.py --plan PATH` for an early schema check.

A `defect_fix` plan must include a new `REG-NNNN` requirement. Add each new requirement as `config/quality_registry.d/<ID>.json`; do not edit the base registry array. The overlay loader and blocking evidence gate validate the combined registry. The branch-collision gate scans real Git refs and reports same-ID/different-entry collisions.

Do not mark a requirement `verified` because a test is merely named. CI must execute the decisive tests successfully before the registry status is changed to `verified`. The local `qe_new_requirement.py` scaffolder is a human developer convenience; GitHub-only agents create the schema-shaped overlay through the allowed GitHub write route and rely on CI validation.

## Registry evidence audit

The blocking `gate-registry-evidence` runs the same non-executing traceability audit as `qe_evidence.py`. It merges the base registry with every per-entry overlay, validates the schema and runtime loader semantics, and checks unique IDs, safe existing test paths, dependency references, and dependency cycles.

A passing evidence audit proves references resolve; it does not prove tests executed or passed. CI test results remain authoritative. Use only the bounded PR report route for CI diagnostics; do not retrieve raw logs, artifacts, or live run data.
