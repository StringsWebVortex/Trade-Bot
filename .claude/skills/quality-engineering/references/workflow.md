# Quality Engineering workflow

1. Scope the change and identify the behavior, requirement, and failure mode.
2. For a defect or production behavior change, prepare the Draft 7 change plan and link the decisive tests.
3. Search the quality registry for an existing requirement before allocating a new REG- ID.
4. Implement on a feature branch. Fetch the current file body and SHA before each update; use a bounded delta write.
5. The PostToolUse quality hook runs the blocking scaffold and registry evidence gates after every file edit.
6. Open or update the pull request. Do not merge or enable auto-merge.
7. Retrieve the central CI verdict with the exact ./scripts/prfail --pr N route. Do not inspect raw Actions records.
8. Mark registry evidence verified only after the decisive test is shown passing by CI.
9. Have the independent reviewer inspect the changed paths, contracts, tests, and documentation before a human merges.

The local qe_gate.py command-line interface is reserved for human maintainers. Automated agents use the hook and CI path above.
