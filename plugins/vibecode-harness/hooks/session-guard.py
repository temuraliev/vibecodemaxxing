#!/usr/bin/env python3
"""Suggest a workflow on each request and remind once when a session grows long."""

import json
import os
import sys

sys.dont_write_bytecode = True
import progress
from hook_state import update_state
from turn_state import begin_turn
from workflow import suggest

MIN_STEPS = int(os.environ.get("VIBECODE_HANDOFF_MIN_STEPS", "70"))
MIN_BYTES = int(os.environ.get("VIBECODE_HANDOFF_MIN_BYTES", "300000"))


def emit_empty():
    sys.stdout.write("{}")
    sys.stdout.flush()


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        emit_empty()
        return
    if not isinstance(data, dict):
        emit_empty()
        return

    if data.get("hook_event_name") == "UserPromptSubmit" or (data.get("hookEventName") == "PreInvocation"
                                                            and data.get("invocationNum", 0) == 0):
        begin_turn(data)
    if os.environ.get("VIBECODE_SESSION_GUARD") == "0":
        emit_empty()
        return
    conv_id = str(data.get("session_id") or data.get("conversationId") or "default")
    try:
        steps = int(data.get("initialNumSteps") or 0)
    except (TypeError, ValueError, OverflowError):
        steps = 0

    transcript_path = data.get("transcript_path") or data.get("transcriptPath")
    transcript_bytes = 0
    if isinstance(transcript_path, str) and transcript_path and os.path.isfile(transcript_path):
        try:
            transcript_bytes = os.path.getsize(transcript_path)
        except OSError:
            transcript_bytes = 0

    message = suggest(data)
    if data.get("session_id") or data.get("conversationId"):
        try:
            checkpoint = progress.prompt(data)
        except progress.ERRORS:
            checkpoint = "Workflow unavailable or stale. Reconcile manually before any edit."
        if checkpoint:
            message = (message + " " + checkpoint).strip()
    remind = steps >= MIN_STEPS or transcript_bytes >= MIN_BYTES
    if remind:
        try:
            with update_state("session", "VIBECODE_SESSION_STATE_FILE") as state:
                if state.get(conv_id):
                    remind = False
                else:
                    state[conv_id] = True
        except OSError:
            # A read-only environment can still deliver the reminder.
            pass
    if remind:
        message = (message + " Long session. For an authorized handoff use session-handoff "
                   "outside the repository. Preserve the task base, decisions and pending checks. "
                   "For a discussion keep the current conversation.").strip()
    if not message:
        emit_empty()
        return
    if data.get("hook_event_name") == "UserPromptSubmit":
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit", "additionalContext": message,
        }}))
    else:
        step = {"systemMessage": message}
        if remind:
            step["metadata"] = {"user_markdown": (
                "> **Vibecode Harness** · Для передачи длинной задачи используй "
                "`session-handoff` вне репозитория. Существующий `HANDOFF.md` оставь на месте."
            )}
        print(json.dumps({"injectSteps": [{"systemMessage": step}]}))


if __name__ == "__main__":
    main()
