---
name: diff-review
description: Critique a specification before coding or review an implementation, PR, architecture or dependency change. Trace real callers and business rules, inspect the complete diff and test evidence, or give a read-only assessment of the existing design.
---

# Review the complete task

For a question about the current architecture without a change, follow the [architecture walkthrough](references/architecture.md) in read-only mode. Start with one action and actual callers. Report findings and uncertainties within that scope. The diff and handoff steps below apply to changes.

## Independence

For independent review the lead should start a fresh read-only subagent who did not implement the change. The [standing instruction](../../rules/AGENTS.md#9-соблюдай-границы-поручения) covers both initial review and rechecks within the assigned task. Do not request approval again. Respect explicit opt-outs and host restrictions. For implementation review give them the user goal, target repo, starting commit or target branch, pre-existing edits, project constraints, acceptance cases and approved UI references. Let them reach their own conclusions from the code. Review is read-only unless the user requests changes. For acceptance or merge follow the [review evidence protocol](references/evidence.md). Read the exact review target from the scope. Submit findings to the authorized caller as a structured decision, without modifying the project or its ledger.

If you authored the implementation, label your pass **self-review**. If independent review is unavailable, keep it pending and give the lead a brief with the inputs above. Opening a separate top-level chat still needs an explicit request. The owner chooses product behaviour and release scope. Technical assessment belongs to the reviewer.

## Reviewing a specification before code

For a pre-code review, use the [draft review protocol](../plan-tdd/references/behavior.md#проверка-постановки) read-only. At high risk, first read only the draft, paraphrase expected actions and saved state, list assumptions and stop (`spec-read`). Do not look up the project or decisions. After returning that report, compare the same draft with independently supplied decisions (`spec-review`). Identify newly exposed gaps. Return the smallest counterexample, missing check, any open owner decision and a verdict on readiness to implement. A pre-code review cannot approve the later code.

## Establish scope

- Before implementation capture `head` and existing changes from `python3 <verification.py> --scope --cwd <project>`. Resolve the helper from the physical path of this skill at `../../hooks/verification.py`.
- At review time supply `--scope --base <original-sha-or-target-branch>`. Prefer the pinned pre-task SHA on a shared branch. For a target branch the helper uses the common ancestor. Carry the original base through handoffs. `EMPTY` denotes a repository before its first commit.
- Review `git diff <resolved-base> HEAD`, `git diff --cached`, `git diff` and the task's untracked files from the scope. For `EMPTY` review the whole initial tree. Inspect both paths of moves. Separate pre-existing work by hunk. Exclude local credentials and unrelated private data.
- Recover a missing base from the task or PR. If it is ambiguous, name the gap and review only the evidence available. A clean working tree alone cannot establish scope.

## Assess impact

For a [planned workflow](../../quality.md#процесс-по-цели-задачи) include the agreed `--intent` and any `--high-risk` or `--ui-impact` in the brief. Check the original scope, actual sequence and role separation. For an observed run add `--observations FILE`. Verify the materials, their order, who made each decision and when. A matching list of steps never supplies independent review, execution evidence for acceptance or owner approval. Report missing observations separately.

Use `python3 -B <harness>/hooks/verification.py --brief --base START_SHA` locally. Add the user goal, prior edits, local rules, approval references and observed evidence before sharing a brief within the authorized scope. Verify the proposed risk against the actual change. For sensitive changes, keep the independent verdict pending until a different reviewer supplies evidence. Use only the scoped technical brief. Exclude chat history, private memory and secrets. Revisit recurring issues listed in the brief.

For a significant technology, architecture or process decision, inspect the [decision evidence](../../quality.md#обоснование-решения) even when the path detector is silent. Check the original sources where allowed. Verify that team practice, documentation and independent trials support the actual choice, that alternatives share criteria and that gaps are justified. Challenge a missing current approach, stale evidence or a claim that a method proves a specific skill. A complete record can still contain a bad decision.

Reconcile the [acceptance cases](../../quality.md#сценарии-приёмки) against actual entry points and tests run. Find one plausible missed case independently. For a changed shared rule, try a second client or failure after a write. Check the assertions and the final data. A mock that forces the expected result can hide the bug. For a configured suite, inspect removed or narrowed requirements, test identities and skips. Evidence for one channel cannot close another. Report an uncovered critical path as insufficient evidence.

For a changed business rule, trace the draft review finding into an executable check. Examine both a permitted and a rejected case, independent expectations, sequence coverage, reproducibility and actual concurrency if claimed. For [mutation evidence](../plan-tdd/references/behavior.md#проверка-чувствительности-теста), verify the exact edit, named assertion and two passing controls. Reject unrelated failures. Explain survivors and separate inconclusive checks from evidence of detection.

For [counterexample search](../plan-tdd/references/behavior.md#поиск-контрпримеров), check how the actions were chosen, the independent rule, the input digest, controls, replay and any untested histories. A reproduced discrepancy can also expose a faulty expectation. Check that the ordinary regression test covers the confirmed defect. Report partial searches explicitly.

1. Trace the user's main scenario and a failure or retry through the changed modules, callers and data. Compare with the acceptance criteria. For defects, challenge the causal explanation with a nearby counterexample. Check the [failure capture](../../quality.md#доказательство-исправления) against the original SHA, issue, test file digest, exact class, test name and assertion. Inspect the test and trusted runner to confirm this pair belongs to that file and is unique across the project, even in files outside the selected suite. Find that same test passing exactly once in the normal suite. A missing capture, changed test, unrelated failure or missing result leaves the repair unverified.
2. For shared rules, dependencies and contracts, follow the [architecture walkthrough](references/architecture.md). Treat the brief's import hints as leads from the working files. Trace actual callers and check other Git versions separately. For React or Next.js behaviour, use `react-nextjs-best-practices` for the installed stack.
3. For affected boundaries check validation, authorization, retries, concurrent writes, partial failures and recovery. Inspect suppression of errors, skipped tests, sensitive output and edits outside scope. In React check server/client boundaries, effects, loading and stale state.
4. Trace changed labels, translations, data contracts, formatting and action availability to the consuming screen. Path detection can miss indirect effects. If users see a change, include `--ui-impact` in the verification plan, brief, final run and any authorized `quality.py record` event even when the path looks unrelated. Apply `verify-ui` and check against the approved reference where available. Confirm that shared components and tokens actually implement the design. State any missing visual evidence.
5. Verify that tests assert the visible result and relevant stored state. Check the project's real quality commands and CI. Run in-scope, local checks after the final edit, using `python3 <verification.py> --cwd <project> --base <resolved-base>` when appropriate. For read-only reviews use existing evidence or a disposable copy. Label skipped checks.

## Report

For a [tracked workflow](../../quality.md#проверка-и-завершение-задачи), use the exact `review_task` from its status for collection and every verdict. Keep the workflow ID and review ID distinct. The implementer checks the whole task, imports the verdict and runs `finish` only after the remaining requirements are satisfied. Never infer owner acceptance from technical completion.

For changed tests and visible actions, inspect the [collector plan and materials](references/evidence.md#сбор-подтверждений). The implementer runs the collector explicitly against trusted inputs. Check the original test identity, the chosen fault, both clean controls and the actual browser action on both viewports. Look for an unrelated passing assertion or a result already visible on entry. Return the decision with the supplied review ID, task, previous ID, target and the exact `capture_sha256` you inspected. Omit machine results from a ready verdict. Report gaps when a scenario cannot run. A local collection never supplies an independent verdict or owner approval.

Inspect `scenario_changes` for removed or changed expectations, channels and test identities. Match each approval to the actual decision, including renames. Check why earlier coverage missed the issue and recheck any stale lesson. A `passed` command result can coexist with `review.independent=pending`. A supplied reference needs an actual independent verdict on this revision.

Inspect every entry in `test_changes` against its previous expectations, including deletions, skipped cases and shared setup. Require a failing control for the defect and a passing control for the intended behaviour. A test with the original name and a weaker assertion can pass with the wrong result. Follow up every open finding by ID. Include the reason and fresh evidence for a fix or dismissal. Reopen a closed finding explicitly. Carry incomplete checks as gaps. Keep technical results, the review verdict and the owner's decision separate.

For a merge decision use the [pre-merge check](../../quality.md#перед-слиянием) in a trusted, isolated checkout. Match the reviewer evidence to the exact reviewed commit and any required owner decision. Include the expected post-release signal and rollback condition. A release or external observation needs separate authorization. After a confirmed incident propose a regression test and, where useful, a focused update to project rules or skills for owner approval.

Follow the [quality workflow](../../quality.md). Record a product outcome only from a real acceptance, request for correction or confirmed escaped defect. Use the same task ID for updates. A green check alone supplies no owner or reviewer approval.

Check [skill proposals](../../quality.md#предложения-по-скилам) separately from test coverage. Verify the skill was used, the omission was confirmed and the examples are distinct. Before accepting a skill change inspect both runs on the same case, a working control and the owner's actual decision. Do not treat a recorded identifier as proof of improvement.

Lead with findings ordered by user impact. For each give the location, reproducible condition, consequence and smallest corrective action. Distinguish blockers from optional improvements. Include the reviewed base and head, local scope, independent or self-review, commands with observed outcomes and unresolved gaps. Recheck fixes against the original base.

In the owner's language, summarize what works, what could still go wrong and any product decision needed. Mark the technical verdict **ready**, **blocked**, or **insufficient evidence**. Required missing checks or outstanding independent review preclude a ready verdict. Release remains a separate user decision.
