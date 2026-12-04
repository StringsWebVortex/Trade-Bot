---
name: review-pr
description: Review a GitHub pull request for bugs, regressions, security issues, and missing tests. Use when reviewing a PR by number, including requests such as "@codex review PR 123".
---

# Review a pull request

When asked to review a pull request:

1. Use the supplied PR number and the repository context to identify the pull request.
2. Review the PR diff and relevant surrounding code. Consider repository guidance such as `AGENTS.md`.
3. Look for concrete, actionable problems: correctness bugs, regressions, security risks, and important missing tests.
4. Report findings first. For each finding, include the file and line reference, explain the impact, and suggest a fix.
5. If you find no actionable issues, say so briefly and mention any significant areas you could not verify.
6. Do not modify files or post comments unless explicitly asked.

Do not report style preferences or speculative concerns as findings.
