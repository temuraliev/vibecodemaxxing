---
name: systematic-debug
description: Use whenever investigating a bug, failing test, build/type error, or unexpected runtime behavior. Do NOT use for greenfield feature creation.
---

# Systematic Debug

Read the [quality workflow](../../quality.md) for recurring issues. Check the project's quality report before repeating an earlier fix. Reproduce the problem with the same issue identifier, test the actual failure, then link the passing regression check when the fix has been verified.

Isolate and fix the true root cause deterministically instead of making blind shotgun edits.

## Hard Bans
- No random edits hoping the error disappears.
- No swallowing errors with empty `try/catch`, disabling lint rules, adding `@ts-ignore` / `any`, or weakening/skipping failing tests.
- If two consecutive fix attempts fail with the same error, stop and re-evaluate your mental model or ask the user.

## Workflow

1. **Reproduce Deterministically**:
   - Read the target project's rules and capture the starting revision and existing edits before changing files.
   - Run the exact failing test, command, or reproduction steps and capture the precise error message, exit code, and stack trace.
2. **Inspect & Form Hypotheses**:
   - Read the failing code, recent `git diff`, callers, types, and runtime inputs/state.
   - State 1–2 concrete hypotheses for *why* the actual behavior diverges from expected behavior, then verify with targeted inspection or temporary diagnostic checks.
   - Trace the first incorrect decision or write. Predict a nearby input that separates the hypotheses, then check it. For example, after a lost booking reply, retry the same key on a full slot and try another customer. Only the retry should return the original ID. Check the stored record and charge count. If the observations contradict the prediction, revise the explanation before editing.
   - Before the fix, capture a focused failing test through the affected entry point. Confirm the failure on the relevant assertion and keep its evidence. Check the [other paths to the same rule](../../quality.md#сценарии-приёмки). If automation is unavailable, record a repeatable case and the gap.
   - Where order, retries or thresholds matter, [search for a counterexample](../plan-tdd/references/behavior.md#поиск-контрпримеров) on a trusted offline copy. Confirm the rule independently. Replay the shortest failing history and a neighbouring success before and after the fix. Keep temporary probes outside the captured diff.
   - For a code fix, follow [failure capture](../../quality.md#доказательство-исправления) while only the regression test has changed from the starting SHA. Use a trusted local suite, a unique assertion message and a project-unique JUnit class and name identifying the file. Protect existing edits. Missing reports, wrong assertions, unrelated exceptions and timeouts leave proof outstanding.
3. **Apply Minimal Root-Cause Fix**:
   - Fix the underlying cause at the appropriate layer with the smallest possible diff.
   - Remove any temporary debug logging.
4. **Regression Test & Full Verification**:
   - Rerun the same regression and check the response and state on each affected path. Verify that the normal suite actually runs the test.
   - Carry the issue ID, unchanged test and failure JSON into the full check with `--base START_SHA --fix ISSUE --regression-test FILE --failure-evidence RED_JSON` and into pre-merge review. If the test changes, reproduce again against the original base. Identify the coverage gap that let the bug escape. After a confirmed normal run, refresh any applicable lesson with `quality.py link`. A changed test file needs another review.
   - If the investigation confirms a missing step in a skill actually used, include [skill feedback](../../quality.md#предложения-по-скилам) with the authorized outcome. Revisit open proposals independently of the linked test. Require a comparison and owner decision before changing a skill.
   - Explain the observed symptom, cause, distinguishing example and before/after result in the owner's language. Identify the command status, independent review status and missing evidence separately.
   - Run project-specific verification after the final edit. Check the full task diff from the starting revision. State which checks passed, failed or were skipped and why.
