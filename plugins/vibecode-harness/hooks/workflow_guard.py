"""Restrict a tool only while its session is waiting on a tracked workflow."""
import re
import shlex
from pathlib import Path

import progress
import agency_state
from turn_state import event_root

SHELL = {"Bash", "shell", "shell_command", "exec_command", "run_command"}
TOOLS = Path(__file__).resolve().parents[1] / "tools"


def design_read(words):
    """Only literal argument lists for the local read commands. No helper-wide exceptions."""
    if len(words) < 4 or words[:2] not in (["python3", "-IB"], ["python3", "-B"]):
        return False
    script, args = words[2], words[3:]
    if script == str(TOOLS / "prototype.py"):
        return words[1] == "-IB" and args == ["--check-browser"]
    if script == str(TOOLS / "visual.py"):
        if args == ["list"]:
            return True
        if len(args) == 2 and args[0] == "inspect":
            image = Path(args[1])
            return (image.is_absolute() and image.suffix.lower() == ".png" and
                    image.resolve() == image and image.is_file() and image.stat().st_nlink == 1)
    if script == str(TOOLS / "handoff.py"):
        return len(args) == 2 and args[0] == "resume" and bool(progress.LABEL.fullmatch(args[1]))
    if script == str(TOOLS / "design.py") and words[1] == "-IB":
        return (len(args) in (2, 4)
                and args[0] in {"product", "style", "color", "typography", "landing", "ux",
                                "web", "chart", "icons", "gsap"}
                and bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 .,+/-]{0,159}", args[1]))
                and (len(args) == 2 or (args[2] == "--limit" and args[3] in ("1", "2", "3", "4", "5"))))
    return False


def reading(command, task):
    # A small positive list. Quoting does not turn a compound shell program into a read.
    if not isinstance(command, str) or re.search(r"[;&|<>$`\\\r\n\x00]", command):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if not words:
        return False
    if words[0] in {"pwd", "cat", "ls", "wc", "head", "tail", "stat"}:
        return True
    if words[0] == "rg":
        return not any(w.startswith(("--pre", "--hostname-bin", "--config")) for w in words)
    if words[0] == "git" and len(words) >= 2:
        return (words[1] in {"status", "diff", "show", "ls-files", "rev-parse", "log"}
                and not any(w.startswith(("--output", "--ext-diff", "--textconv", "--open-files",
                                           "--exec", "--format=", "-o", "-O")) for w in words[2:]))
    if task and not re.search(r"[*?\[\]{}~()]", command) and design_read(words):
        return True
    if words[:2] != ["python3", "-B"] or len(words) < 4:
        return False
    here = Path(__file__).resolve().parent
    if words[2] == str(here / "progress.py"):
        if words[3:5] == [task, "test-prototype"]:
            return len(words) == 5 or (len(words) == 7 and words[5] == "--session"
                                       and bool(progress.DIGEST.fullmatch(words[6])))
        return len(words) >= 5 and words[3] == task and words[4] in {
            "status", "options", "reopen-options", "raise-risk", "spec-read", "spec-review", "checked"}
    if words[2] == str(here / "verification.py"):
        return words[3] in {"--plan", "--scope", "--brief"}
    return words[2:] == [str(here / "quality.py"), "report"]


def resource_command(command, task):
    """Spec QA needs a slot before any code changes. Only allow the fixed local ledger."""
    if not isinstance(command, str) or not re.fullmatch(r"[a-zA-Z0-9_./ -]+", command):
        return False
    prefix = "python3 -IB " + str(TOOLS / "resources.py") + " "
    if not command.startswith(prefix):
        return False
    label = r"[a-z0-9][a-z0-9._-]{0,63}"
    return bool(re.fullmatch(
        rf"(?:status {task}|reserve {task} {label} {label} (?:light|standard|complex)"
        rf"|result {task} {label} (?:completed|failed|cancelled) {label}"
        rf"|resume {task} [1-9][0-9]* {label})", command[len(prefix):]))


def literal_script(path):
    """Match only the fixed path as a single shell word, including plugin roots with spaces."""
    value = str(path)
    forms = {shlex.quote(value)}
    if "'" not in value:
        forms.add("'" + value + "'")
    if not any(char in value for char in ('"', '\\', '$', '`')):
        forms.add('"' + value + '"')
    return "(?:" + "|".join(re.escape(form) for form in sorted(forms)) + ")"


def handoff_save(command, task):
    """Only the card owner can save this task before implementation. The
    optional Bash heredoc is quoted and exactly one line of literal data."""
    if not isinstance(command, str):
        return False
    helper = literal_script(TOOLS / "handoff.py")
    return bool(re.fullmatch(
        rf"python3 -B {helper} save {task}(?: --previous [0-9a-f]{{64}})?"
        r"(?: <<'VIBECODE_NOTE'\n\{[^\r\n\x00]*\}\nVIBECODE_NOTE\n?)?", command))


def handoff_command(command, row, actor):
    """A pending receiver may read this note and acknowledge its exact revision."""
    if not isinstance(command, str) or not row or row.get("handoff", {}).get("receiver") != actor:
        return False
    helper = literal_script(TOOLS / "handoff.py")
    progress_cli = literal_script(TOOLS.parent / "hooks/progress.py")
    key = row["task"]
    return bool(re.fullmatch(
        rf"python3 -B (?:{helper} resume {key}|"
        rf"{progress_cli} {key} accept-handoff [0-9a-f]{{64}}(?: --session {actor})?)", command))


def only_prototype(root, cwd, name, args, row):
    if name == "apply_patch":
        patch = args.get("command")
        if not isinstance(patch, str):
            return False
        lines = patch.strip().splitlines()
        if len(lines) < 3 or lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
            return False
        entries = [line.strip() for line in lines[1:-1] if line.strip().startswith("***")]
        if len(entries) != 1:
            return False
        match = re.fullmatch(r"\*\*\* (?:Add|Update) File: (.+)", entries[0])
        if not match:
            return False
        value = match[1]
    elif name in {"write_file", "edit_file", "write_to_file", "replace_file_content",
                  "multi_replace_file_content"}:
        values = [args[k] for k in ("Path", "TargetFile", "file_path") if k in args]
        if len(values) != 1 or not isinstance(values[0], str):
            return False
        value = values[0]
    else:
        return False
    path = Path(cwd or root) / value
    expected = [progress.prototype_file(root, row["prototype"])]
    if row.get("test"):
        expected.append(progress.test_file(root, row["prototype"], row["test"]))
    return path in expected and path.resolve() == path


def archived_command(command, row, actor):
    """Only the closing session may inspect its archive or retry an idempotent finish."""
    if (not row or not row.get("closed") or row["owner"] != actor
            or re.search(r"[;&|<>$\\\r\n\x00]", command)):
        return False
    words = shlex.split(command)
    script = str(Path(__file__).resolve().with_name("progress.py"))
    return (len(words) >= 5 and words[:4] == ["python3", "-B", script, row["task"]]
            and words[4] in {"status", "finish"} and words[5:] in ([], ["--session", actor]))


def client_command(command, actor):
    """Only the fixed local CLI, with no shell expressions, pipes or redirections."""
    if not isinstance(command, str):
        return False
    script = str(TOOLS / "agency.py")
    if not re.fullmatch(r"[a-zA-Z0-9_./-]+", script):
        return False
    pattern = (rf"python3 -IB {re.escape(script)} "
               r"(?:start|status|propose|technical|operator|measure|note|context|recover|follow-up|promise|settle"
               r"|workflow|reserve|dispatch|continue-run|result|resolve|board)"
               rf"(?: --session {actor})?(?: --revision [0-9]+)?(?: --data '[^'\r\n\x00]+')?")
    return bool(re.fullmatch(pattern, command))


def denial(data, name, args, command):
    if not (data.get("session_id") or data.get("conversationId")):
        return None
    try:
        root = event_root(data)
    except progress.ERRORS:
        return None  # No Git workflow here. The ordinary shell guard is still applied.
    try:
        actor = progress.session(data, root)
        journal = name in SHELL and client_command(command, actor)
        if (name in SHELL and isinstance(command, str) and "agency.py" in command
                and "--session" in command and not journal):
            return "Проверь команду журнала и ключ текущего сеанса."
        if agency_state.waiting(root, actor) and not (
                journal or (name in SHELL and reading(command, None))):
            return "Внедрение ожидает решения. Сверь tools/agency.py status и согласованный этап."
        if not progress.location(root).exists():
            return None
        with progress.coordinated(root) as (state, sessions, tasks):
            task = sessions.get(actor)
            row = tasks.get(task)
            owner = row and row["owner"] == actor
            if (task and task.startswith("!") and name in SHELL
                    and handoff_command(command, tasks.get(task[1:]), actor)):
                return None
            if name in SHELL and isinstance(command, str) and "progress.py" in command:
                # The hook knows the real caller even on clients without CODEX_THREAD_ID.
                named = re.findall(r"\bwf-[0-9a-f]{16}\b", command)
                keys = re.findall(r"\b[0-9a-f]{64}\b", command)
                if named and (not owner or any(key != task for key in named)):
                    if len(named) == 1 and archived_command(command, tasks.get(named[0]), actor):
                        return None
                    return "Cannot change another session's workflow."
                if "--session" in command and actor not in keys:
                    return "Workflow session does not match the caller."
            if task is None:
                return None
            if journal or (name in SHELL and reading(command, task if owner else None)):
                return None
            if not owner:
                return "Workflow moved or unavailable. Reconcile this task before edits."
            if name in SHELL and resource_command(command, task):
                return None
            progress.inspect(root, row, state)
            if name in SHELL and handoff_save(command, task):
                return None
            step = progress.phase(row)
            if step == "implement":
                return None
            if step in {"prototype", "reference"} and only_prototype(
                    root, data.get("cwd"), name, args, row):
                # Editing a screen invalidates previous observations even before the next Stop.
                progress.invalidate(row)
                return None
            return f"Workflow {task}: waiting for {step}. Read only or record the required milestone."
    except progress.ERRORS:
        return "Workflow stale or unreadable. Check task and Git state before editing."
