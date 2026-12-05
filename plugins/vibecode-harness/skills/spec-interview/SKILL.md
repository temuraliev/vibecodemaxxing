---
name: spec-interview
description: Use when starting a new feature, non-trivial refactor, or ambiguous task before writing code. Do NOT use for trivial 1-line fixes or pure factual questions.
---

# Spec Interview

Clarify intent, boundaries, and acceptance criteria *before* modifying application code. Agents amplify ambiguity; front-loading decisions prevents wasted iterations.

## Workflow

1. **Read-Only Discovery**:
   - Quickly inspect relevant existing files, types, schemas, and project `AGENTS.md` to understand current patterns and avoid asking questions the codebase already answers.
2. **Targeted Interview (3–6 Sharp Questions)**:
   - Ask focused questions covering only unresolved decisions:
     - Core user flow and expected outputs
     - Data contracts / TypeScript types / API shapes
     - Edge cases, empty states, and error handling
     - Explicit non-goals (what must NOT be touched or built yet)
     - High-risk boundaries (auth, DB schema, external APIs)
   - Keep questions concise; offer recommended defaults where sensible.
3. **Write `SPEC.md`**:
   - Once answered, write (or update) `SPEC.md` at the workspace root (or feature folder) with:
     - **Goal**: 1–2 sentences on the outcome.
     - **Non-Goals**: Explicit exclusions.
     - **Contracts & Architecture**: Affected files, API/type shapes, state transitions.
     - **Edge Cases & Error States**: How failures and boundary inputs behave.
     - **Acceptance Criteria**: Concrete, testable checklist (`[ ] ...`).
4. **Gate Before Implementation**:
   - Present a short summary of `SPEC.md` and wait for user confirmation before switching to implementation (`plan-tdd`).
