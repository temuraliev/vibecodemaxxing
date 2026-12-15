# Architecture through one user action

Use this for a change to a shared rule, state owner, contract, dependency or module boundary. For a small local fix check the affected caller and its regression test. Keep conclusions in the current plan or review unless the project already maintains a decision record.

## Before editing

1. Walk one real action from its entry points through the decision and data store to the observed result. Name actual files or symbols. Search for other callers, background jobs and existing tests. Check which dependency directions local rules allow.
2. Identify the authoritative rule and stored state. Distinguish derived views and caches. What has to stay true across every entry point? Check an old client or record if changing the contract.
3. Pick the smallest change that keeps the rule in one place. Compare a new library or layer with the closest existing capability. Explain the missing capability, owning module, compatibility, runtime cost and how to remove it. Check manifest and lockfile changes against actual imports. Keep a single adapter if it isolates a real external service, failure or platform constraint.
4. Choose the most consequential failure. Trace a repeated request, a concurrent update or a partial write through to what the person sees. Specify the expected stored result and the check that should expose a mistake.

Explain the decision to the owner in their language. A short action → decision → saved state → visible result is usually enough. If the alternatives affect behaviour, recovery, cost or scope, give the trade-off and a recommendation, then clarify the unresolved choice. Resolve routine code organization locally.

## During implementation and review

- Exercise one end-to-end slice early. When a second caller, new dependency or duplicated rule appears, check whether it can reuse the existing path. Review the affected change only.
- Follow callers in the source, including ones outside the diff. Use the project's boundary checks and tests. The local review brief gives starting points for some imports. Confirm indirect calls, aliases, dependency injection, events and older consumers separately.
- Test through a public entry point and assert both the visible result and relevant state after the failure. For a rewrite, compare with current behaviour first. Keep an existing public interface if that avoids unrelated migration.
- Report the most important proven risk first with the path, consequence, evidence and smallest remedy. Label remaining uncertainty. A new folder or a shorter file alone does not demonstrate improvement.

## Example

A customer reserves the last place in a workshop through a bot or the website. Both should call the same reservation rule. The store decides availability at write time. If the reply is lost after the write, repeating the same request should return the original reservation. A different customer should see that no places remain.

Check both entry points, one repeat after a lost reply and two competing requests. Assert a single reservation, zero places left and the appropriate message to each customer. A test of the display counter alone would miss a duplicate booking.
