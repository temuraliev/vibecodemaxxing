# Global Vibecode Harness Rules

These rules establish the baseline engineering contract across all repositories. If the current workspace has its own `AGENTS.md`, follow its stack-specific rules and verification commands as well.

## 1. Decisions Before Code
- For any non-trivial feature, architectural change, or ambiguous requirement, clarify key design decisions, edge cases, and data contracts *before* editing code (use the `spec-interview` skill).
- Never guess undocumented business rules, destructive behavior, or API schemas when a short question resolves ambiguity.

## 2. Verification Discipline (Backpressure)
- Before claiming any code task is complete, verify changes deterministically:
  - Run `./scripts/verify.sh` if it exists in the repository.
  - Otherwise run the project's typecheck, linter, and test suite.
- Never claim checks pass without running them after your final edit, and never declare victory while checks fail.

## 3. Minimal, Root-Cause Changes
- Keep edits tightly scoped to the task. Avoid unrelated refactors or dead code.
- Never silence errors with `@ts-ignore`, `@ts-expect-error`, `any` casts, empty `catch` blocks, disabled lint rules, or relaxed/skipped test assertions just to get a green build.
- Fix root causes rather than patching symptoms.

## 4. Trust Boundaries (Always Confirm First)
- Pause and ask for explicit confirmation before:
  - Destructive database migrations (`DROP`, `TRUNCATE`, non-nullable columns without defaults, `prisma migrate reset`, forced schema pushes).
  - Rewriting shared git history (`push --force`, `reset --hard` on shared branches).
  - Changes to authentication, authorization, billing/payments, or production deployment/secrets.

## 5. Skill Routing
- `spec-interview`: Before building a new feature or unclear task — produces `SPEC.md`.
- `plan-tdd`: When implementing from `SPEC.md` or clear requirements — writes `PLAN.md` and follows Red → Green → Refactor.
- `systematic-debug`: When fixing bugs, failing tests, or build/type errors — enforces root-cause analysis + regression test.
- `diff-review`: Before committing, opening a PR, or handing back completed feature work — audits `git diff` against `SPEC.md`.
