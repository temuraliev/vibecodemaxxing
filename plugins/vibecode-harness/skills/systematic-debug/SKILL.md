---
name: systematic-debug
description: Use whenever investigating a bug, failing test, build/type error, or unexpected runtime behavior. Do NOT use for greenfield feature creation.
---

# Systematic Debug

Isolate and fix the true root cause deterministically instead of making blind shotgun edits.

## Hard Bans
- No random edits hoping the error disappears.
- No swallowing errors with empty `try/catch`, disabling lint rules, adding `@ts-ignore` / `any`, or weakening/skipping failing tests.
- If two consecutive fix attempts fail with the same error, stop and re-evaluate your mental model or ask the user.

## Workflow

1. **Reproduce Deterministically**:
   - Run the exact failing test, command, or reproduction steps and capture the precise error message, exit code, and stack trace.
2. **Inspect & Form Hypotheses**:
   - Read the failing code, recent `git diff`, callers, types, and runtime inputs/state.
   - State 1–2 concrete hypotheses for *why* the actual behavior diverges from expected behavior, then verify with targeted inspection or temporary diagnostic checks.
3. **Apply Minimal Root-Cause Fix**:
   - Fix the underlying cause at the appropriate layer with the smallest possible diff.
   - Remove any temporary debug logging.
4. **Regression Test & Full Verification**:
   - Add or update a regression test that fails without the fix and passes with it.
   - Run `./scripts/verify.sh` (or the project's typecheck, lint, and test commands) after the final edit and confirm everything passes.
