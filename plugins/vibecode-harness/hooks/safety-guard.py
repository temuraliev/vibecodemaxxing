#!/usr/bin/env python3
"""PreToolUse guard for Antigravity and Codex shell events."""

import json
import re
import sys

sys.dont_write_bytecode = True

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


def evaluate(cmd):
    for pattern, reason in DENY_PATTERNS:
        if pattern.search(cmd):
            return "deny", reason
    for pattern, reason in FORCE_ASK_PATTERNS:
        if pattern.search(cmd):
            return "force_ask", reason
    return "allow", None


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw) if raw.strip() else {}
        if not isinstance(data, dict):
            raise TypeError("Invalid event")
    except (TypeError, ValueError):
        print(json.dumps({"decision": "deny", "reason": "Invalid hook payload."}))
        return

    codex = data.get("hook_event_name") == "PreToolUse"
    call = data.get("toolCall") if isinstance(data.get("toolCall"), dict) else {}
    name = data.get("tool_name") if codex else call.get("name")
    args = data.get("tool_input") if codex else call.get("args")
    args = args if isinstance(args, dict) else {}
    cmd = args.get("CommandLine") or args.get("command") or args.get("cmd") or ""
    if isinstance(cmd, list):
        cmd = " ".join(str(part) for part in cmd)
    decision, reason = evaluate(cmd if isinstance(cmd, str) and name != "apply_patch" else "")
    if decision != "deny" and (data.get("session_id") or data.get("conversationId")):
        from workflow_guard import denial
        blocked = denial(data, name if isinstance(name, str) else "", args, cmd)
        if blocked:
            decision, reason = "deny", blocked
    if codex:
        # A neutral result leaves the host's approval rules in force.
        payload = {}
        if reason:
            payload["hookSpecificOutput"] = {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask" if decision == "force_ask" else "deny",
                "permissionDecisionReason": reason,
            }
    else:
        payload = {"decision": decision}
        if reason:
            payload["reason"] = reason
    print(json.dumps(payload))


if __name__ == "__main__":
    main()
