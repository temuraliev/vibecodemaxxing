---
name: plan-tdd
description: Use when implementing a feature or change from a spec or clear requirements using structured planning and test-driven development. Do NOT use for quick exploratory questions.
---

# Plan & TDD Implementation

Turn clear requirements or `SPEC.md` into verified, working code through small atomic steps and strict Red → Green → Refactor cycles.

## Workflow

1. **Load Context**:
   - Read `SPEC.md` (if present) and the repository's `AGENTS.md`.
   - Identify the verification command (`./scripts/verify.sh` or `typecheck` / `lint` / `test`).
2. **Write Atomic `PLAN.md`**:
   - Break work into small steps (each touching 1–3 files) with an explicit check per step.
   - Note dependencies and ordering (e.g., types/schemas → core logic/tests → UI/routes).
3. **Execute Red → Green → Refactor per Step**:
   - **Red**: Write a failing unit/integration test (or strict TypeScript type contract) covering the step's expected behavior and edge cases. Run the test to confirm it fails for the right reason.
   - **Green**: Implement the minimal clean code needed to make the test and typecheck pass. Avoid `any`, `@ts-ignore`, or speculative abstractions.
   - **Refactor**: Clean up duplication or naming while keeping tests green.
4. **Track Progress for Multi-Step Work**:
   - For multi-session or complex tasks, record completed steps and key decisions in `progress.md` so a fresh session can resume cleanly.
5. **Final Verification Gate**:
   - Run `./scripts/verify.sh` (if present) or the full typecheck + lint + test suite after the final edit.
   - Never report completion while any check fails. Recommend running `diff-review` before commit/PR.

## Architecture Discipline (Deep Modules)
- Prefer **deep modules** (simple public interface, rich implementation) over chains of shallow pass-through wrappers.
- Apply the **deletion test**: if removing a helper/wrapper concentrates logic cleanly rather than scattering complexity, inline or delete it.
- Follow **"one adapter = hypothetical seam, two = real"** — do not invent abstract interfaces or DI layers for a single implementation.
- **Test the public interface**, not internal helper splits, so refactoring internals stays cheap and tests remain durable.
