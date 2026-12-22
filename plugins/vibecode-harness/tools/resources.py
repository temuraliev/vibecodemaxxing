"""Local admission for ordinary subagent work. Does not launch or stop a client."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

PLUGIN = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PLUGIN / "hooks"), str(PLUGIN / "tools")]
import budget
from hook_state import fcntl, update_state

LABEL = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
OUTCOMES = ("completed", "failed", "cancelled")


def require(ok):
    if not ok:
        raise ValueError("Check resource journal, task, attempt and cycle")


def location():
    """All linked worktrees of one local repository share a pool."""
    common = Path(os.fsdecode(subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        stderr=subprocess.DEVNULL).removesuffix(b"\n"))).resolve(strict=True)
    identity = common.stat()
    key = hashlib.sha256(os.fsencode(common) + f"/{identity.st_dev}/{identity.st_ino}".encode()).hexdigest()
    path = Path.home() / ".local/state/vibecode-harness/resources" / (key + ".json")
    top = Path(os.fsdecode(subprocess.check_output(
        ["git", "rev-parse", "--show-toplevel"], stderr=subprocess.DEVNULL).removesuffix(b"\n"))).resolve()
    # Git may list an external gitdir instead of its primary tree. Check every
    # ancestor of the future file, including .git pointer files in linked trees.
    require(not path.is_relative_to(top) and not path.is_relative_to(common))
    require(not any(os.path.lexists(parent / ".git") for parent in path.parents))
    for item in (path, path.with_name(path.name + ".lock")):
        require(item.is_absolute() and item.resolve() == item
                and (not item.exists() or (item.is_file() and item.stat().st_nlink == 1)))
    require(fcntl is not None)
    return path


def summary(task):
    policy = budget.limits({"size": task["size"]})
    attempts = [a for a in task["attempts"].values() if a["cycle"] == task["cycle"]]
    done = sorted((a for a in attempts if "status" in a), key=lambda a: a["order"])
    active = len(attempts) - len(done)
    balance = budget.balance(policy["attempts"], [a["status"] for a in done], active)
    return dict(policy, **balance, cycle=task["cycle"], active=active)


def apply(tasks, active, command, name, args, at):
    require(all(isinstance(x, str) and LABEL.fullmatch(x) for x in (name, *args)))
    task = tasks.get(name)
    if command == "reserve":
        key, role, size = args
        require(size in budget.PROFILES)
        if task is None:
            task = dict(size=size, cycle=1, attempts={}, resumes=[])
        require(size == task["size"])
        prior = task["attempts"].get(key)
        if prior:
            require(prior["role"] == role)
            return "closed" if "status" in prior else "reconcile"
        if summary(task)["pause"]:
            return "paused"
        if len(active) >= budget.PARALLEL:
            return "busy"
        task["attempts"][key] = dict(key=key, role=role, at=at, cycle=task["cycle"])
        tasks[name] = task
        active.add((name, key))
        return "reserved"

    require(task)
    if command == "result":
        key, status, evidence = args
        require(status in OUTCOMES)
        record = task["attempts"][key]
        if "status" in record:
            require((record["status"], record["evidence"]) == (status, evidence))
            return "closed"
        order = sum("status" in row for row in task["attempts"].values())
        record.update(status=status, evidence=evidence, finished=at, order=order)
        active.remove((name, key))
        return "recorded"

    require(command == "resume")
    cycle, evidence = args
    state = summary(task)
    require(cycle == str(task["cycle"]) and not state["active"] and state["pause"])
    task["resumes"].append(dict(cycle=task["cycle"], reason=state["pause"], evidence=evidence, at=at))
    task["cycle"] += 1
    return "resumed"


def execute(command, name, args):
    path = location()
    require(LABEL.fullmatch(name))
    with update_state("resources", default=path, strict=True) as stored:
        if path.exists():
            require(stored.keys() == {"version", "events"} and stored["version"] == 1
                    and isinstance(stored["events"], list))
        events = stored.get("events", [])
        tasks, active = {}, set()
        for event in events:
            require(isinstance(event, list) and len(event) == 4 and isinstance(event[2], list)
                    and isinstance(event[3], str) and datetime.fromisoformat(event[3]).tzinfo)
            require(apply(tasks, active, *event) in ("reserved", "recorded", "resumed"))
        decision = "status"
        if command != "status":
            event = [command, name, args, datetime.now(timezone.utc).isoformat(timespec="seconds")]
            decision = apply(tasks, active, *event)
            if decision in ("reserved", "recorded", "resumed"):
                stored.update(version=1, events=[*events, event])
        pending = [dict(task=k, **tasks[k]["attempts"][key]) for k, key in sorted(active)]
        view = dict(task=name, decision=decision, project_active=pending,
                    free=budget.PARALLEL - len(active), authorizes_actions=False)
        if name in tasks:
            task = tasks[name]
            view.update(summary(task), history=list(task["attempts"].values()), resumes=task["resumes"])
        if decision == "reserved":
            view["spawn_agent"] = dict(fork_turns="none", reasoning_effort=view["effort"])
        return view


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="command", required=True)
    actions.add_parser("report").add_argument("--day", metavar="YYYY-MM-DD")
    for action, fields in (("status", ()), ("reserve", ("key", "role", "size")),
                           ("result", ("key", "status", "evidence")), ("resume", ("cycle", "evidence"))):
        cli = actions.add_parser(action)
        cli.add_argument("task")
        for field in fields:
            cli.add_argument(field)
        cli.set_defaults(fields=fields)
    args = parser.parse_args()
    try:
        if args.command == "report":
            from usage import daily
            result = daily(args.day)
        else:
            result = execute(args.command, args.task, [getattr(args, field) for field in args.fields])
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, RecursionError):
        parser.error("Проверь проект, журнал, профиль, ключ попытки и номер цикла. Выдача закрыта.")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
