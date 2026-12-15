---
name: plan-tdd
description: Use when implementing a feature or change from a spec or clear requirements using structured planning and test-driven development. Do NOT use for quick exploratory questions.
---

# Plan & TDD Implementation

Implement one user outcome at a time. Carry the same acceptance cases from the task or specification through planning, tests and review.

## Workflow

1. **Load Context**:
   - Read `SPEC.md` (if present) and the repository's `AGENTS.md`.
   - Before editing, capture the starting commit and existing local changes. From this skill's physical directory resolve `../../hooks/verification.py`. Run `python3 <verification.py> --scope --cwd <project>` and keep the returned `head` as the task base across checkpoints and handoffs. Preserve other work in progress.
   - Check the project's actual verification commands in its instructions and CI. Preview detection with `python3 <verification.py> --plan --cwd <project>`.
   - Check the [workflow checkpoint](../../quality.md#контроль-шагов-и-продолжение-задачи). For a new screen or high risk missed by the prompt, start it before editing when supported. For high risk, [record the fresh reading before disclosing decisions, then the positive comparison](references/behavior.md#проверка-постановки) before the first write. Keep the final independent verdict separate. If the hook is unavailable, state that and follow the same steps manually.
2. **Plan the first working slice**. Keep the plan in the task for small changes. For larger tasks use the project's plan or `PLAN.md` and link to the specification.
   - Before implementing a significant technology, architecture or process decision, apply the [decision check](../../quality.md#обоснование-решения). Show the owner the alternatives, evidence, limitations and practical consequences. Include the current approach. Compare actual team workflows separately from tool trials. Document gaps when sources are unavailable or outside the permitted scope.
   - Save the decision in the task diff, validate with `--plan --changed PATH --decision FILE` and carry the same record into review. Decide significance from impact as well as detected paths. Keep changes small enough to test and review individually.
   - Before changing a shared rule, state owner, dependency or interface, use the [architecture walkthrough](../diff-review/references/architecture.md). Trace the actual callers, explain the decision and choose one failure to test. Include the result in the current plan.
   - Follow the [scenario guide](../../quality.md#сценарии-приёмки). For each critical case list affected entry points, expected response and stored effects, selected test and how to run it. Include a realistic counterexample. Check the project's actual test discovery and any configured scenarios. Review impact hints and look for missing callers yourself.
   - For substantial work check the draft review and carry corrections into acceptance cases. For rules over ranges, retries or event sequences follow [testing a rule](references/behavior.md#проверка-свойства). Derive expected results from the agreement independently of production logic. Exercise small domains exhaustively or generate varied histories, then preserve the shortest reproducible failure.
   - Order small, complete behaviours by risk and dependency. Start with one action through the public interface and its observable effect. For a migration, capture what already works before changing it. Keep characterization tests distinct from proof of a defect.
3. **Run Red → Green → Refactor for each change**
   - On a [tracked first screen](../../quality.md#как-проходит-новый-экран), wait for the choice and any required draft review. For a self-contained HTML prototype with a declared action, write its `.ui-test.json` first. Use `test-prototype` with the initial screen to observe the missing behaviour, then rerun after implementation. Keep the project's full tests for the authorized implementation step.
   - **Red**. Write the smallest test for a new behaviour or reproduce the defect. Run it before the fix. Confirm it fails on the relevant assertion. A broken import, unavailable service or test filtered out gives no such evidence. If it already passes, investigate the fixture and expectations. Keep the command, case, test path and failure for review. For a defect, [capture the named failure](../../quality.md#доказательство-исправления) while only the regression test differs from the original base. Carry the evidence into the full check and pre-merge review.
   - **Green**. Make the smallest coherent change and rerun that exact test. Check both the response and actual state, including forbidden side effects. Test through each affected entry point. Check repeat or concurrent requests and recovery when the rule demands it.
   - For important rules involving state, retries or thresholds, derive actions from real entry points and run a [counterexample search](references/behavior.md#поиск-контрпримеров) outside Stop on trusted offline inputs. Use independent expectations. Reproduce the shortest disagreement, check the rule and save confirmed failures as normal regression tests. Report coverage and limits. If unsupported, try a concrete failure case manually and mark the gap.
   - **Refactor**. Simplify while keeping the tests green. For a consequential rule, challenge one specific assertion using a [targeted mutation](references/behavior.md#проверка-чувствительности-теста) in an isolated copy or the project's equivalent. Record the test and outcome. Keep this separate from Stop and use only trusted offline checks. If the change survives, check whether it actually alters the required behaviour before adding tests.
4. **Track Progress for Multi-Step Work**:
   - Follow the [selected workflow](../../quality.md#процесс-по-цели-задачи). For multi-session work preserve decisions, the original base and outstanding checks through [session-handoff](../session-handoff/SKILL.md). Keep transfer notes outside the worktree.
5. **Final Verification Gate**:
   - Run the project's required verification after the final edit. Where applicable, use `python3 <verification.py> --cwd <project> --base <task-base>`. Inspect the result of each command. A skipped check is outstanding.
   - Match cases against tests actually executed by the standard suite. Mark manual checks separately. If a test was missed, fix discovery within scope or report the gap. Include the failing and passing evidence for a fix.
   - Run `diff-review` across the complete change and include its scope and verification results when handing off. Report unresolved failures explicitly.

## Keep the design easy to change
- Preview the affected paths via `verification.py --plan --changed PATH`. Use the real diff with `--base START_SHA` before handoff. Keep existing architecture suites. Pick the applicable module boundary or business invariant, check for existing coverage, and add a focused regression if the task changes it. Follow the [quality workflow](../../quality.md) for missing checks, pending browser checks and review depth.
- Prefer **deep modules** (simple public interface, rich implementation) over chains of shallow pass-through wrappers.
- Apply the **deletion test**: if removing a helper/wrapper concentrates logic cleanly rather than scattering complexity, inline or delete it.
- Introduce a boundary when it isolates a specific rule or volatile dependency. At the first working slice, check for duplicate decisions and avoid further layers without a concrete reason.
- **Test the public interface**, not internal helper splits, so refactoring internals stays cheap and tests remain durable.
