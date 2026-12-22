"""Compare the active turn with its own start, even in a dirty checkout."""

import hashlib
import os
import subprocess

from hook_state import update_state
from verification import git, path_key, project_root, review_scope, verification_files


def event_root(data):
    paths = data.get("workspacePaths")
    for folder in [data.get("cwd"), *(paths if isinstance(paths, list) else [])]:
        if isinstance(folder, str) and os.path.isdir(folder):
            return project_root(folder)
    raise ValueError("Missing working directory")


def turn_key(data, root):
    session = data.get("session_id") or data.get("conversationId")
    if not session:
        return None
    # Keep the existing workflow identities. A pre-upgrade turn cache without
    # a host is ambiguous, so let Stop check the whole change on a cache miss.
    host = "codex" if data.get("hook_event_name") else "antigravity"
    if data.get("vibecode_client") == "claude":
        host = "claude"
    key = hashlib.sha256(os.fsencode(f"{root}\0{session}")).hexdigest()
    return hashlib.sha256((host + key).encode()).hexdigest()


def snapshot(root):
    scope = review_scope(root, None)
    # Include the index separately, even if the working copy didn't change.
    index = git(root, "diff", "--cached", "--raw", "--no-abbrev", "--no-renames", "-z")
    entries = index.rstrip("\0").split("\0")
    staged = dict(zip(entries[1::2], entries[::2]))
    files = {}
    for name in verification_files(scope):
        path = root / name
        digest = hashlib.sha256(os.fsencode(staged.get(name, "")))
        try:
            meta = path.lstat()
        except FileNotFoundError:
            digest.update(b"deleted")
        else:
            # No file contents or names go into the turn state.
            digest.update(
                str(
                    (meta.st_mode, meta.st_ino, meta.st_size, meta.st_mtime_ns, meta.st_ctime_ns)
                ).encode()
            )
            if not path.is_symlink() and path.is_dir():
                return None  # submodule changes can leave timestamps intact
        files[path_key(name)] = digest.hexdigest()
    return {"head": scope["head"], "files": files}


def begin_turn(data):
    if os.environ.get("VIBECODE_VERIFY_ON_STOP") == "0":
        return
    try:
        root = event_root(data)
        key = turn_key(data, root)
        if key:
            current = snapshot(root)
            with update_state("turns", "VIBECODE_TURN_STATE_FILE") as state:
                # Some hosts send a fresh start event during a continuation.
                previous = state.get(key)
                if isinstance(previous, dict) and previous.get("pending"):
                    return
                if current:
                    state[key] = current
                else:
                    state.pop(key, None)
    except (ValueError, OSError, subprocess.SubprocessError):
        # No usable baseline means Stop must fall back to normal verification.
        return


def turn_base(data, root):
    """Keep the original exclusions throughout an unsuccessful sequence."""
    explicit = os.environ.get("VIBECODE_VERIFY_BASE")
    key = turn_key(data, root)
    retry = data.get("stop_hook_active") or data.get("continuationActive")
    if explicit or not key:
        return False, explicit, set(), None
    try:
        with update_state("turns", "VIBECODE_TURN_STATE_FILE") as state:
            before = state.get(key)
        current = snapshot(root)
        ticket = (key, before, current) if current else None
        if (
            not isinstance(before, dict)
            or not isinstance(before.get("head"), str)
            or not isinstance(before.get("files"), dict)
            # A fresh prompt or cached success is never evidence of a failed attempt.
            or (retry and before.get("pending") is not True)
        ):
            return False, None, set(), ticket
        if current == before and not retry:
            return True, None, set(), None
        unchanged = set()
        if current:
            unchanged = {
                path
                for path, digest in current["files"].items()
                if before["files"].get(path) == digest
            }
        return False, before["head"], unchanged, ticket
    except (ValueError, OSError, subprocess.SubprocessError):
        return False, None, set(), None


def workflow_key(root, task, version=None):
    """The failed version normally differs from the version that fixes it."""
    fields = [str(root), task]
    if version is not None:  # Previous clients recorded version-specific retry keys.
        fields.extend(version[k] for k in ("branch", "base", "head", "snapshot"))
    return hashlib.sha256(os.fsencode("\0".join(fields))).hexdigest()


def settle_workflow(root, task, version, previous=None):
    subjects = {workflow_key(root, task), workflow_key(root, task, version)}
    if previous:
        subjects.add(workflow_key(root, task, previous))
    with update_state("turns", "VIBECODE_TURN_STATE_FILE", strict=True) as state:
        for key, entry in list(state.items()):
            if isinstance(entry, dict) and entry.get("pending") and entry.get("workflow") in subjects:
                del state[key]


def remember_result(ticket, status, workflow=None):
    if not ticket or status not in {"passed", "failed"}:
        return
    key, before, current = ticket
    try:
        with update_state("turns", "VIBECODE_TURN_STATE_FILE") as state:
            if state.get(key) == before:
                if status == "passed":
                    # Commands may modify files. Cache only the input we actually checked.
                    state[key] = current
                else:
                    # Without a prompt snapshot, the first Stop checked all dirty files.
                    # Pin its HEAD, without excluding those files from the next attempt.
                    initial = {"head": current["head"], "files": {}}
                    if (
                        isinstance(before, dict)
                        and isinstance(before.get("head"), str)
                        and isinstance(before.get("files"), dict)
                    ):
                        initial = before
                    state[key] = {
                        "head": initial["head"],
                        "files": initial["files"],
                        "pending": True,
                    }
                    if workflow:
                        state[key]["workflow"] = workflow
    except OSError:
        pass
