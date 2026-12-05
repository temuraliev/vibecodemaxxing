#!/usr/bin/env python3
"""PreInvocation hook that warns once when a session grows long (context rot guard)."""

import json
import os
import sys

STATE_PATH = os.environ.get(
    "VIBECODE_SESSION_STATE_FILE", "/tmp/vibecode-session-guard-state.json"
)
MIN_STEPS = int(os.environ.get("VIBECODE_HANDOFF_MIN_STEPS", "70"))
MIN_BYTES = int(os.environ.get("VIBECODE_HANDOFF_MIN_BYTES", "300000"))
MAX_STATE_ENTRIES = 200


def emit_empty():
    sys.stdout.write("{}")
    sys.stdout.flush()


def load_state():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state):
    try:
        if len(state) > MAX_STATE_ENTRIES:
            keys = list(state.keys())[-MAX_STATE_ENTRIES:]
            state = {k: state[k] for k in keys}
        tmp_path = STATE_PATH + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        os.replace(tmp_path, STATE_PATH)
    except Exception:
        pass


def main():
    if os.environ.get("VIBECODE_SESSION_GUARD") == "0":
        emit_empty()
        return

    raw = sys.stdin.read()
    try:
        data = json.loads(raw) if raw.strip() else {}
    except Exception:
        emit_empty()
        return

    conv_id = str(data.get("conversationId") or "default")
    state = load_state()
    if state.get(conv_id):
        emit_empty()
        return

    try:
        steps = int(data.get("initialNumSteps") or 0)
    except Exception:
        steps = 0

    transcript_path = data.get("transcriptPath")
    transcript_bytes = 0
    if isinstance(transcript_path, str) and transcript_path and os.path.isfile(transcript_path):
        try:
            transcript_bytes = os.path.getsize(transcript_path)
        except Exception:
            transcript_bytes = 0

    if steps < MIN_STEPS and transcript_bytes < MIN_BYTES:
        emit_empty()
        return

    state[conv_id] = True
    save_state(state)

    payload = {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": (
                        "Session length threshold reached. After finishing the current step, "
                        "remind the user to run the `session-handoff` skill (HANDOFF.md) or "
                        "`/compact` before starting the next task so context stays sharp."
                    ),
                    "metadata": {
                        "user_markdown": (
                            "> **Vibecode Harness:** Сессия стала длинной — чтобы избежать "
                            "*context rot*, после текущего шага лучше сделать `session-handoff` "
                            "(`HANDOFF.md`) или `/compact` и продолжить в новом чате."
                        )
                    },
                }
            }
        ]
    }
    sys.stdout.write(json.dumps(payload))
    sys.stdout.flush()


if __name__ == "__main__":
    main()
