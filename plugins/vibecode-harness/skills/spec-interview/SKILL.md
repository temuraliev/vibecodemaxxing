---
name: spec-interview
description: Clarify product behaviour for a feature, an ambiguous request or a risky change before coding. Identify existing behaviour, affected entry points, unresolved decisions and testable acceptance cases. Skip simple edits and factual questions.
---

# Agree on behaviour

## Discover first

Read the project's rules and any existing specification. Trace one real action through the public entry points, rule, stored data and response. Inspect relevant tests and how the normal suite selects them. Use the [scenario guide](../../quality.md#сценарии-приёмки) and the impact hints in a read-only plan. Look separately for consumers outside the import graph, including scheduled work, callbacks and other clients. Mark inaccessible paths as unknown.

For a migration, use current working behaviour as the reference. Separate what must stay, intentional changes and suspected defects. For a new flow, derive concrete examples from the requested outcome. Record assumptions and exclusions. In a discussion, keep the proposal in chat.

## Resolve the decisions that matter

Ask only about open choices that affect users, scope, data or architecture. Group independent questions briefly. Explain each choice through an example, consequences and a recommendation, in the owner's language. Keep meaningful technical choices accessible. Resolve routine engineering details from the project. Clear, authorized requirements can proceed without a new round of questions.

Example — “Two clients request the last seat. The first reservation succeeds, then the notification fails. Should the seat stay reserved? I recommend keeping it and retrying the notification so nobody else can take the same seat.”

## Challenge the draft before implementation

For a significant behaviour change, keep the original goal, confirmed decisions and open assumptions distinct from the draft. State the rule in product language before deriving expectations from the code. Give a success and its nearest failure for each affected entry. Include what must hold after a sequence of actions and identify the same request on retry.

Use the [pre-code review](../plan-tdd/references/behavior.md#проверка-постановки) to look for a dropped decision, a contradiction and a concrete implementation that could pass the proposed tests while breaking the goal. For consequential choices within an assigned task the lead calls an independent reviewer under the [standing instruction](../../rules/AGENTS.md#9-соблюдай-границы-поручения) without asking again. If blocked, label self-review and leave required review pending. Record any correction and the check that will protect it. Escalate unresolved product choices to the owner.

## Hand off one short specification

- State the goal, scope, exclusions, source of truth, public contracts and agreed changes.
- For each important outcome give a stable case name, entry points, starting data and action, visible result, stored state and side effects. Include what must stay unchanged. Choose the most likely overlooked failure or interaction from the actual risk. Explain why it matters.
- Include a concrete acceptance check for each entry. Flag missing evidence, decisions and outside dependencies. For a small change a few lines in the task suffice. For substantial work use the project's existing format or a focused `SPEC.md` under the feature when writing is in scope. Keep a single source, link to it from the plan.
- Summarize the result to the owner. Wait on unresolved choices before dependent work. Respect explicit design approvals and any project gates. Pass agreed cases to `plan-tdd` once implementation is authorized.
