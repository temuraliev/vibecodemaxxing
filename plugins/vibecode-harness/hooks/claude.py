"""Translate Claude Code events to the shared hook processes. No client calls."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

PLUGIN = Path(__file__).resolve().parents[1]
PREFIX = "vibecode-harness:"
HANDLERS = {"UserPromptSubmit": "session-guard.py", "PreToolUse": "safety-guard.py",
            "Stop": "verify-on-stop.py"}


def context(event, message):
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": message}}


def profile(agent):
    # The same front matter supplies Antigravity's paths and Claude's scoped names.
    if not isinstance(agent, str) or not agent.startswith(PREFIX):
        return {}
    for path in (PLUGIN / "agents").glob("*.md"):
        header = path.read_text(encoding="utf-8").split("---", 2)[1]
        if agent == PREFIX + re.search(r"^name: (.+)$", header, re.M)[1]:
            skills = json.loads(re.search(r"^skills: (.+)$", header, re.M)[1])
            names = ", ".join("/" + PREFIX + Path(item).name for item in skills)
            return context("SubagentStart",
                           f"Профиль {path}. Доступные методики по задаче — {names}. "
                           f"Инструкции и материалы читай в {PLUGIN}/skills/<имя>/SKILL.md. "
                           "Соблюдай границы задания. Не делегируй дальше.")
    return {}


def required(data, key):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(key)
    return value


def tool(data):
    name = required(data, "tool_name")
    args = data.get("tool_input")
    if not isinstance(args, dict):
        raise ValueError("tool_input")
    if name in {"Bash", "PowerShell"}:
        return "Bash", {"command": required(args, "command")}
    if name == "NotebookEdit":
        return name, {"notebook_path": required(args, "notebook_path")}
    if name in {"Write", "Edit", "MultiEdit"}:
        return "write_file" if name == "Write" else "edit_file", {"file_path": required(args, "file_path")}
    raise ValueError("tool_name")


def handle(event, data):
    if not isinstance(data, dict) or data.get("hook_event_name") != event:
        raise ValueError("event")
    if event == "SessionStart":
        if data.get("source") in ("resume", "fork"):
            # The transcript keeps the rules this chat began with.
            return {}
        rules = (PLUGIN / "rules/AGENTS.md").read_text(encoding="utf-8")
        # The manifest starts the other handlers only in projects that set this variable.
        control = ("Для progress.py и agency.py добавляй --session с ключом Workflow session текущего чата."
                   if os.environ.get("VIBECODE_CLAUDE_HOOKS") == "1" else
                   "Контроль хода в этом проекте не включён. Этапы веди вручную по quality.md из плагина. "
                   "Журнал внедрения, согласования в нём и автономный режим здесь недоступны.")
        return context(event, rules + f"\nКорень плагина — {PLUGIN}. Сверь правила текущего проекта. "
                       "Для выбора процесса читай agents/workflow_architect.md из плагина. "
                       "Вызывай /vibecode-harness:<имя скила>. " + control)
    if event == "SubagentStart":
        return profile(data.get("agent_type"))
    payload = dict(hook_event_name=event, session_id=required(data, "session_id"),
                   cwd=required(data, "cwd"), vibecode_client="claude")
    if not Path(payload["cwd"]).is_absolute() or not Path(payload["cwd"]).is_dir():
        raise ValueError("cwd")
    if event == "PreToolUse":
        payload["tool_name"], payload["tool_input"] = tool(data)
    elif event == "UserPromptSubmit":
        payload.update(prompt=required(data, "prompt"), transcript_path=data.get("transcript_path"))
    elif event == "Stop":
        payload["stop_hook_active"] = bool(data.get("stop_hook_active"))
    # Reuse the trusted entry points without importing anything from the project directory.
    command = [sys.executable, "-EsB", str(PLUGIN / "hooks" / HANDLERS[event])]
    result = subprocess.run(command, input=json.dumps(payload), text=True, capture_output=True, check=True)
    return json.loads(result.stdout)


def response(event, data):
    try:
        return handle(event, data)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        message = "Ошибка события Vibecode Harness. Проверь подключение плагина до продолжения."
        if event == "PreToolUse":
            return {"hookSpecificOutput": {"hookEventName": event, "permissionDecision": "deny",
                                           "permissionDecisionReason": message}}
        if event == "UserPromptSubmit":
            return {"decision": "block", "reason": message}
        return {"systemMessage": message}


if __name__ == "__main__":
    try:
        data = json.load(sys.stdin)
    except ValueError:
        data = None
    print(json.dumps(response(sys.argv[1], data)))
