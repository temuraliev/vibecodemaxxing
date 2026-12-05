#!/usr/bin/env python3
"""Stop hook with zero-config verification for scripts/verify.sh or package.json."""

import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

STATE_PATH = os.environ.get("VIBECODE_VERIFY_STATE_FILE", "/tmp/vibecode-verify-state.json")
MAX_CONTINUATIONS = 2
TAIL_LINES = 50
PACKAGE_SCRIPT_KEYS = ("verify", "typecheck", "check")
JS_TS_PATHSPECS = ("*.ts", "*.tsx", "*.js", "*.jsx", "*.mjs", "*.cjs")
CHEAT_PATTERNS = (
    re.compile(r"@ts-ignore\b"),
    re.compile(r"@ts-expect-error\b"),
    re.compile(r"eslint-disable(?:-next-line|-line)?\b"),
    re.compile(r"\b(?:it|test|describe)\.skip\s*\("),
    re.compile(r"\b(?:it|test|describe)\.only\s*\("),
)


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


def _version_key(path):
    parts = re.findall(r"\d+", os.path.basename(os.path.dirname(path)))
    return tuple(int(p) for p in parts)


def build_env():
    env = os.environ.copy()
    home = os.path.expanduser("~")
    candidates = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        os.path.join(home, ".volta", "bin"),
        os.path.join(home, ".bun", "bin"),
        os.path.join(home, ".local", "share", "fnm", "aliases", "default", "bin"),
        os.path.join(home, ".asdf", "shims"),
        os.path.join(home, ".local", "share", "mise", "shims"),
    ]
    nvm_bins = glob.glob(os.path.join(home, ".nvm", "versions", "node", "*", "bin"))
    if nvm_bins:
        nvm_bins.sort(key=_version_key)
        candidates.append(nvm_bins[-1])

    current_path = env.get("PATH", "")
    path_parts = [p for p in current_path.split(os.pathsep) if p]
    extra = [c for c in candidates if os.path.isdir(c) and c not in path_parts]
    if extra:
        env["PATH"] = os.pathsep.join(path_parts + extra)

    env["CI"] = "true"
    return env


def detect_package_manager(root, path_env):
    lock_candidates = []
    if os.path.isfile(os.path.join(root, "pnpm-lock.yaml")):
        lock_candidates.append("pnpm")
    elif os.path.isfile(os.path.join(root, "yarn.lock")):
        lock_candidates.append("yarn")
    elif os.path.isfile(os.path.join(root, "bun.lockb")) or os.path.isfile(
        os.path.join(root, "bun.lock")
    ):
        lock_candidates.append("bun")

    if "npm" not in lock_candidates:
        lock_candidates.append("npm")

    for pm in lock_candidates:
        if shutil.which(pm, path=path_env):
            return pm
    return None


def resolve_verify_command(root, env):
    verify_script = os.path.join(root, "scripts", "verify.sh")
    if os.path.isfile(verify_script) and os.access(verify_script, os.X_OK):
        return [verify_script], "scripts/verify.sh"

    pkg_path = os.path.join(root, "package.json")
    if not os.path.isfile(pkg_path):
        return None, None

    try:
        with open(pkg_path, "r", encoding="utf-8") as fh:
            pkg = json.load(fh)
    except Exception:
        return None, None

    scripts = pkg.get("scripts")
    if not isinstance(scripts, dict):
        return None, None

    chosen_key = None
    for key in PACKAGE_SCRIPT_KEYS:
        val = scripts.get(key)
        if isinstance(val, str) and val.strip():
            chosen_key = key
            break

    if not chosen_key:
        return None, None

    pm = detect_package_manager(root, env.get("PATH", ""))
    if not pm:
        return None, None

    if pm == "yarn":
        cmd = ["yarn", chosen_key]
        label = "yarn {}".format(chosen_key)
    else:
        cmd = [pm, "run", chosen_key]
        label = "{} run {}".format(pm, chosen_key)
    return cmd, label


def extract_tail(text):
    lines = [line for line in text.splitlines() if line.strip()]
    return "\n".join(lines[-TAIL_LINES:])


def find_diff_cheating(root):
    if os.environ.get("VIBECODE_ALLOW_SUPPRESSIONS") == "1":
        return []

    has_head = (
        subprocess.run(
            ["git", "-C", root, "rev-parse", "--verify", "HEAD"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        ).returncode
        == 0
    )

    diff_cmd = ["git", "-C", root, "diff"]
    if has_head:
        diff_cmd.append("HEAD")
    diff_cmd.extend(["--unified=0", "--"])
    diff_cmd.extend(JS_TS_PATHSPECS)

    try:
        proc = subprocess.run(
            diff_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
        )
    except Exception:
        return []

    if proc.returncode != 0 or not proc.stdout:
        return []

    findings = []
    current_file = "unknown"
    for line in proc.stdout.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:]
            continue
        if line.startswith("+++ ") or not line.startswith("+"):
            continue
        added = line[1:]
        if "vibecode-allow:" in added:
            continue
        if any(pat.search(added) for pat in CHEAT_PATTERNS):
            findings.append("{}: {}".format(current_file, added.strip()))
            if len(findings) >= 10:
                break

    return findings


def handle_failure(state, state_key, entry, reason_text, hash_source):
    err_hash = hashlib.sha256(hash_source.encode("utf-8")).hexdigest()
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
    emit_continue(reason_text)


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

    findings = find_diff_cheating(root)
    if findings:
        findings_text = "\n".join(findings)
        reason = (
            "Anti-testwashing guard detected forbidden suppressions or skipped tests "
            "in added diff lines. Fix the root cause (or add '// vibecode-allow: <reason>' "
            "only if strictly unavoidable):\n\n{}".format(findings_text)
        )
        handle_failure(state, state_key, entry, reason, findings_text)
        return

    env = build_env()
    cmd, label = resolve_verify_command(root, env)
    if not cmd:
        emit_stop()
        return

    try:
        proc = subprocess.run(
            cmd,
            cwd=root,
            env=env,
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
        output = partial + "\n{} timed out after 25s.".format(label)
    except Exception as exc:
        rc = 1
        output = "Failed to execute {}: {}".format(label, exc)

    if rc == 0:
        if state_key in state:
            del state[state_key]
            save_state(state)
        emit_stop()
        return

    tail = extract_tail(output) or "{} failed with no output.".format(label)
    reason = "{} failed (exit {}). Fix these errors before finishing:\n\n{}".format(
        label, rc, tail
    )
    handle_failure(state, state_key, entry, reason, tail)


if __name__ == "__main__":
    main()
