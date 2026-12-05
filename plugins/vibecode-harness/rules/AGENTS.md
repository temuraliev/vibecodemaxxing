# Global Vibecode Harness Rules

These rules target failure modes that still trip frontier models. Keep project-specific details in the repository's own `AGENTS.md`.

## 1. Surface Assumptions — Stop on Ambiguity
- State non-obvious assumptions explicitly before acting.
- If a request has multiple interpretations or unclear boundaries, stop and ask rather than guessing silently.

## 2. Research Before Deciding (Evidence-First)
- For non-trivial architecture, tooling, library, API, or methodology decisions, do not answer from stale memory or generic defaults.
- First look up current official docs, recent studies/benchmarks, and real-world practices of leading teams/practitioners (via web search or live docs when available), then ground recommendations in current evidence.

## 3. Simplicity First
- Build only what was asked — no speculative abstractions, wrapper layers, or "future-proofing."
- If 200 lines can be written clearly in 50, write 50.

## 4. Surgical Diffs
- Touch only the lines required for the task. Never reformat unrelated code, rewrite adjacent comments, or remove pre-existing code unless explicitly asked.

## 5. Goal-Driven Verification
- Turn vague tasks into verifiable criteria (failing test or concrete check → green run).
- Always run commands non-interactively (`CI=true`, `--run`) so test runners never hang in watch mode.
- Never claim checks pass without running them after the final edit.

## 6. Trust Boundaries
- Pause and confirm explicitly before:
  - Destructive DB migrations (`DROP`, `TRUNCATE`, `prisma migrate reset`, forced schema pushes).
  - Rewriting shared git history (`push --force`, `reset --hard`).
  - Changes to authentication, authorization, billing/payments, secrets, or production deploys/publishes.

## 7. Compounding Lessons (`# LESSONS`)
- When the user corrects a recurring project mistake or preference, offer to add a single-line rule under `# LESSONS` in the project's `AGENTS.md` (only if removing it would cause the mistake again).

## 8. Bundled Skills
- `spec-interview`: New features, non-trivial refactors, or ambiguous tasks before code (`SPEC.md`).
- `plan-tdd`: Structured `PLAN.md` + Red → Green → Refactor implementation.
- `systematic-debug`: Root-cause bug investigation + regression test.
- `diff-review`: Independent `git diff` audit against `SPEC.md` before commit/PR.
- `bootstrap-agents-md`: Create or trim a lean project `AGENTS.md` (30–60 lines, zero fluff).
