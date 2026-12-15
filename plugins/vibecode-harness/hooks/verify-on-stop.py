#!/usr/bin/env python3
"""Translate the local verification result into each host's stop protocol."""

import copy
import hashlib
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
import completion
import progress
import quality
from hook_state import update_state
from turn_state import event_root, remember_result, turn_base
from verification import verify

MAX_CONTINUATIONS = 2


def check_event(data, codex):
    if not codex and data.get("terminationReason") != "NO_TOOL_CALL":
        return {"status": "skipped", "reason": "Not a normal stop"}
    root = event_root(data)
    stale = {"root": str(root), "status": "failed",
             "reason": "Workflow stale or unavailable. Check the original task and Git before edits."}
    try:
        ticket = progress.before_stop(root, data)
    except progress.ERRORS:
        return stale
    turn = turn_base(data, root)
    result, full = run_checks(root, data, ticket, turn)
    try:
        if ticket:
            progress.after_stop(root, ticket, result, full, turn[3])
        else:
            remember_result(turn[3], result["status"])
        return result
    except progress.ERRORS:
        return {**stale, "reason": result["reason"] + ". " + stale["reason"]}


def run_checks(root, data, workflow, turn):
    ui = high = False
    unchanged, revision, prior, _ = turn
    if workflow:
        row = dict(workflow[0], current=workflow[1])
        # before_stop and after_stop still enforce the frozen scope and update
        # the handoff snapshot. The application suite belongs to implementation.
        if progress.phase(row) != "implement" or row.get("extension_start") == row["current"]:
            return {"status": "skipped", "reason": "Полная проверка отложена до этапа реализации."}, False
        if row.get("checking"):
            return {"status": "skipped", "reason": "Идёт полная проверка."}, False
        try:
            high, ui, fix = completion.requirements(row, quality.read(root))
        except progress.ERRORS:
            return {"status": "skipped", "reason": "Не удалось прочитать журнал проверок."}, False
        # The shorter Stop must not repeat a pinned full check or replay its inputs.
        if (row.get("manual_result") and completion.has_full_check(row, ui, fix)
                and os.environ.get("VIBECODE_VERIFY_BASE") in (None, "", row["current"]["base"])):
            return dict(copy.deepcopy(row["manual_result"]), root=str(root), status="passed", source="check",
                        reason="Полная проверка этой версии уже пройдена."), False
    if unchanged:
        return {"status": "skipped", "reason": "No changes in this turn"}, False
    if not revision and (data.get("stop_hook_active") or data.get("continuationActive")):
        return {"status": "skipped", "reason": "Missing retry history. Verify from original --base"}, False
    result = verify(root, dirty_only=True, revision=revision, prior=prior, ui_impact=ui, high_risk=high)
    if workflow:
        # A subsequent turn may exclude unchanged files or start at a later commit.
        target = workflow[1]
        return result, not prior and (revision or target["head"]) == target["base"]
    review = result.get("review")
    if review and result["reason"] != "Clean working tree":
        result["reason"] += (
            f". Review ({review['risk']}, independent={review['independent']}): "
            + ", ".join(review["required"])
        )
        if review.get("ui_evidence"):
            result["reason"] += ", ui=" + review["ui_evidence"]
        if review.get("test_review"):
            result["reason"] += ", test-review=" + review["test_review"]
    return result, False


def retry_failure(data, result, codex):
    if codex:
        # Codex sends this flag on a continuation requested by a Stop hook.
        return not data.get("stop_hook_active", False)

    key = str(data.get("conversationId") or "default") + ":" + result["root"]
    digest = hashlib.sha256(result["reason"].encode()).hexdigest()
    with update_state("verify", "VIBECODE_VERIFY_STATE_FILE") as state:
        previous = state.pop(key, {}) if data.get("continuationActive") else {}
        if not isinstance(previous, dict) or type(previous.get("retries", 0)) is not int:
            previous = {}
        retries = previous.get("retries", 0)
        if previous.get("last_hash") == digest or retries >= MAX_CONTINUATIONS:
            state[key] = {"retries": MAX_CONTINUATIONS, "last_hash": digest}
            return False
        state[key] = {"retries": retries + 1, "last_hash": digest}
        return True


def response(data):
    codex = data.get("hook_event_name") == "Stop"
    if os.environ.get("VIBECODE_VERIFY_ON_STOP") == "0":
        if codex:
            return {}
        return {"decision": "stop", "status": "skipped", "reason": "Verification disabled"}
    try:
        result = check_event(data, codex)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result = {"status": "skipped", "reason": str(exc)}
    retry = False
    if result["status"] == "failed":
        try:
            retry = retry_failure(data, result, codex)
        except OSError:
            # Keep the failed verdict even if retry state cannot be saved.
            retry = not data.get("continuationActive", False)

    if codex:
        message = (f"{result['reason']} [{result['status']}]" if result.get("workflow")
                   else f"[{result['status']}] {result['reason']}")
        if result.get("warning"):
            message += ". " + result["warning"]
        if retry:
            return {"decision": "block", "reason": message}
        return {"systemMessage": message}
    return {"decision": "continue" if retry else "stop", **result}


def main():
    try:
        data = json.load(sys.stdin)
        if not isinstance(data, dict):
            raise TypeError("Invalid stop payload")
    except (TypeError, ValueError):
        print(
            json.dumps({"decision": "stop", "status": "skipped", "reason": "Invalid stop payload"})
        )
        return
    print(json.dumps(response(data)))


if __name__ == "__main__":
    main()
