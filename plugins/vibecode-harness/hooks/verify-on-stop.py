#!/usr/bin/env python3
"""Stop hook that runs ./scripts/verify.sh on dirty git repos with loop protection."""

import hashlib
import json
import os
import subprocess
import sys

STATE_PATH = os.environ.get("VIBECODE_VERIFY_STATE_FILE", "/tmp/vibecode-verify-state.json")
MAX_CONTINUATIONS = 2
TAIL_LINES = 50


def emit_stop():
    sys.stdout.write(json.dumps({"decision": "stop"}))
    sys.stdout.flush()


def emit_continue(reason):
    sys.stdout.write(json.dumps({"decision": "continue", "reason": reason}))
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
        tmp_path = STATE_PATH + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        os.replace(tmp_path, STATE_PATH)
    except Exception:
        pass


def resolve_root(data):
    cwd = data.get("cwd")
    if isinstance(cwd, str) and cwd and os.path.isdir(cwd):
        return cwd
    workspaces = data.get("workspacePaths") or []
    if isinstance(workspaces, list) and workspaces:
        first = workspaces[0]
        if isinstance(first, str) and first and os.path.isdir(first):
            return first
    return None


def is_dirty_git_repo(root):
    try:
        proc = subprocess.run(
            ["git", "-C", root, "status", "--porcelain"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
        )
    except Exception:
        return False

    if proc.returncode != 0:
        return os.environ.get("VIBECODE_VERIFY_NON_GIT") == "1"

    return bool(proc.stdout.strip())


def extract_tail(text):
    lines = [line for line in text.splitlines() if line.strip()]
    return "\n".join(lines[-TAIL_LINES:])


def main():
    if os.environ.get("VIBECODE_VERIFY_ON_STOP") == "0":
        emit_stop()
        return

    raw = sys.stdin.read()
    try:
        data = json.loads(raw) if raw.strip() else {}
    except Exception:
        emit_stop()
        return

    if data.get("terminationReason") != "NO_TOOL_CALL":
        emit_stop()
        return

    root = resolve_root(data)
    if not root:
        emit_stop()
        return

    verify_script = os.path.join(root, "scripts", "verify.sh")
    if not (os.path.isfile(verify_script) and os.access(verify_script, os.X_OK)):
        emit_stop()
        return

    if not is_dirty_git_repo(root):
        emit_stop()
        return

    conv_id = str(data.get("conversationId") or "default")
    state_key = "{}:{}".format(conv_id, os.path.realpath(root))
    continuation_active = bool(data.get("continuationActive", False))

    state = load_state()
    if not continuation_active:
        entry = {"retries": 0, "last_hash": ""}
    else:
        entry = state.get(state_key) or {"retries": 0, "last_hash": ""}

    if int(entry.get("retries", 0)) >= MAX_CONTINUATIONS:
        emit_stop()
        return

    try:
        proc = subprocess.run(
            [verify_script],
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=25,
        )
        rc = proc.returncode
        output = proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        rc = 124
        partial = exc.stdout or ""
        if isinstance(partial, bytes):
            partial = partial.decode("utf-8", errors="replace")
        output = partial + "\nscripts/verify.sh timed out after 25s."
    except Exception as exc:
        rc = 1
        output = "Failed to execute scripts/verify.sh: {}".format(exc)

    if rc == 0:
        if state_key in state:
            del state[state_key]
            save_state(state)
        emit_stop()
        return

    tail = extract_tail(output) or "scripts/verify.sh failed with no output."
    err_hash = hashlib.sha256(tail.encode("utf-8")).hexdigest()

    if err_hash == entry.get("last_hash"):
        state[state_key] = {"retries": MAX_CONTINUATIONS, "last_hash": err_hash}
        save_state(state)
        emit_stop()
        return

    state[state_key] = {
        "retries": int(entry.get("retries", 0)) + 1,
        "last_hash": err_hash,
    }
    save_state(state)

    emit_continue(
        "scripts/verify.sh failed (exit {}). Fix these errors before finishing:\n\n{}".format(
            rc, tail
        )
    )


if __name__ == "__main__":
    main()
