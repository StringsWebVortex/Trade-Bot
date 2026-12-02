# Quality Engineering Workflow

1. **Classify the change.** Identify whether it is a defect fix, production behaviour change, security change, test-only change, tooling change, or documentation change.
2. **Record the plan before implementation.** Create `docs/quality/change-plans/<change-id>.json` on the feature branch. Include the existing requirement IDs, decisive tests, failure mode, blast radius, and rollback.
3. **Record defects permanently.** A defect fix adds a new `REG-NNNN` entry as `config/quality_registry.d/<ID>.json`. Never append to the base registry array or overwrite an existing ID. The runtime loader merges overlays; CI validates their schema and semantics.
4. **Implement and verify through the reviewed branch.** Add or update decisive tests. Agents use GitHub MCP only; they do not run local test, lint, build, or QE commands.
5. **Use CI as the execution authority.** The blocking `gate-change-plans` validates plans and PR plan coverage. `gate-registry-evidence` validates the merged registry. The repository CI executes the tests and other required gates.
6. **Read only the bounded verdict.** Use `./scripts/prfail --pr <PR_NUMBER>` for the compact PR result. Do not inspect raw logs, artifacts, caches, or live workflow data.
7. **Update evidence status only after success.** A requirement becomes `verified` only after its decisive CI tests pass. Keep incomplete evidence `planned` or `partial`; accepted gaps require an explicit human-authored waiver.
