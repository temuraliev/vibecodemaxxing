#!/usr/bin/env python3
"""PreToolUse safety guard hook for run_command in Antigravity."""

import json
import re
import sys

DENY_PATTERNS = [
    (
        re.compile(
            r"(?:^|[;&|]\s*)rm\s+(?:-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r)\s+(?:/(?:\s|$|\*)|~(?:/?\s|$|\*)|\$HOME(?:/?\s|$|\*)|\"\$HOME\"(?:/?\s|$|\*)|\.\.?(?:/?\s|$))"
        ),
        "Blocked catastrophic recursive deletion of root, home, or current directory.",
    ),
    (
        re.compile(r"--no-preserve-root\b"),
        "Blocked destructive --no-preserve-root flag.",
    ),
    (
        re.compile(r"\bmkfs(?:\.[a-zA-Z0-9]+)?\b"),
        "Blocked filesystem formatting command (mkfs).",
    ),
    (
        re.compile(r"\bdd\b.*\bof=/dev/"),
        "Blocked raw disk write (dd of=/dev/...).",
    ),
    (
        re.compile(r":\(\)\s*\{"),
        "Blocked fork bomb pattern.",
    ),
    (
        re.compile(r"\b(?:curl|wget|nc|ncat)\b[^\n]*\.env\b"),
        "Blocked potential exfiltration of .env file over the network.",
    ),
]

FORCE_ASK_PATTERNS = [
    (
        re.compile(r"\bgit\s+push\b[^\n]*(?:--force\b|-f\b|--force-with-lease\b)"),
        "Force-pushing can overwrite remote git history. Confirm explicitly.",
    ),
    (
        re.compile(r"\bgit\s+reset\s+--hard\b"),
        "git reset --hard discards uncommitted changes. Confirm explicitly.",
    ),
    (
        re.compile(r"\b(?:DROP\s+TABLE|DROP\s+DATABASE|TRUNCATE\s+TABLE)\b", re.IGNORECASE),
        "Destructive SQL statement detected. Confirm explicitly.",
    ),
    (
        re.compile(r"\bprisma\s+migrate\s+reset\b|\bdrizzle-kit\s+push\b[^\n]*--force\b"),
        "Destructive database schema/migration command detected. Confirm explicitly.",
    ),
    (
        re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+publish\b"),
        "Publishing a package is irreversible. Confirm explicitly.",
    ),
]


def emit(decision, reason=None):
    payload = {"decision": decision}
    if reason:
        payload["reason"] = reason
    sys.stdout.write(json.dumps(payload))
    sys.stdout.flush()


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw) if raw.strip() else {}
    except Exception:
        emit("deny", "Invalid JSON payload passed to safety-guard hook.")
        return

    tool_call = data.get("toolCall") or {}
    args = tool_call.get("args") or {}
    cmd = args.get("CommandLine") or args.get("command") or ""

    if not isinstance(cmd, str) or not cmd.strip():
        emit("allow")
        return

    for pattern, reason in DENY_PATTERNS:
        if pattern.search(cmd):
            emit("deny", reason)
            return

    for pattern, reason in FORCE_ASK_PATTERNS:
        if pattern.search(cmd):
            emit("force_ask", reason)
            return

    emit("allow")


if __name__ == "__main__":
    main()
