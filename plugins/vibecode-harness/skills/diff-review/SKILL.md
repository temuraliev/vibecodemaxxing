---
name: diff-review
description: Use before committing, opening a PR, or finishing a feature to audit the current git diff for bugs, regressions, security issues, and spec compliance.
---

# Diff Review

Perform an independent, skeptical audit of the current working tree diff before handing code to the user or merging.

## Workflow

1. **Inspect Scope & Spec Compliance**:
   - Run `git status` and `git diff` (plus `git diff --cached` if staged).
   - Compare every changed file against `SPEC.md` acceptance criteria (if present) or the original user request. Flag unrequested edits or missing criteria.
2. **Audit Code & TS/JS Pitfalls**:
   - Check for silent error suppression, new `any` casts, `@ts-ignore`, or unvalidated external inputs (API bodies, query params, env vars).
   - In TypeScript/React/Next.js: look for unhandled promises, race conditions, stale React closures/effect deps, server/client boundary leaks, or missing loading/error states.
   - Check for hardcoded secrets, leaked `.env` values, debug `console.log`, or overly broad file edits.
   - Verify test quality: ensure tests assert real behavior rather than tautologies or over-mocked stubs.
3. **Run Verification**:
   - Run `./scripts/verify.sh` (or typecheck + lint + test) and record the exact observed outcome.
4. **Output Decision Summary**:
   - **Blockers** (must fix before commit/merge)
   - **Warnings** (non-blocking risks or follow-ups)
   - **Verification Status** (exact command run + pass/fail)
   - **Ready to Merge?** (`Yes` / `No — fix blockers first`)
