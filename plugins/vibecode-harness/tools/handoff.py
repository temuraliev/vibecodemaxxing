"""Explicit, local handoffs. Read a short structured note from stdin, never a transcript."""

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))
import review_scope
from hook_state import update_state
from quality import label
from review_evidence import COMMIT, DIGEST
from scenarios import fields, read_local, text, unique_keys
from verification import git, project_root, review_scope as git_scope
from workflow import ROUTES

LIMIT = 32768


def location(root, task):
    key = hashlib.sha256(os.fsencode(root)).hexdigest()
    directory = Path.home() / ".local/state/vibecode-harness/handoffs" / key
    path = directory / (label(task) + ".json")
    for item in (path, path.with_name(path.name + ".lock")):
        if (not item.is_absolute() or item.is_relative_to(root) or item.resolve() != item
                or (item.exists() and (not item.is_file() or item.stat().st_nlink != 1))):
            raise ValueError("Unsafe handoff storage")
    return path, key


def validate_note(note):
    fields(note, "target", "intent", "goal", "initial", "decisions", "done", "checks", "next")
    target = note["target"]
    fields(target, "base", "head", "snapshot")
    for ref in (target["base"], target["head"]):
        if ref != "EMPTY" and not COMMIT.fullmatch(text(ref)):
            raise ValueError("Use the full, original Git revision")
    if not DIGEST.fullmatch(text(target["snapshot"])) or text(note["intent"]) not in ROUTES:
        raise ValueError("Invalid snapshot or intent")
    fields(note["checks"], "passed", "failed", "pending")
    text(note["goal"])
    text(note["next"])
    for values in (note["initial"], note["decisions"], note["done"], *note["checks"].values()):
        if not isinstance(values, list):
            raise ValueError("Expected a list of short notes")
        for value in values:
            text(value)
    if len(json.dumps(note)) > LIMIT:
        raise ValueError("Shorten the handoff")


def current(root, base):
    scope = git_scope(root, base)
    branch = review_scope.branch(root, scope["head"], git)
    return branch, review_scope.target(root, scope, git)


def load(path, project, task):
    state = json.loads(read_local(path, LIMIT * 2), object_pairs_hook=unique_keys)
    fields(state, "project", "task", "branch", "revision", "note")
    if (state["project"] != project or state["task"] != task
            or not DIGEST.fullmatch(text(state["revision"]))):
        raise ValueError("Wrong project, task or revision")
    text(state["branch"])
    validate_note(state["note"])
    return state


def save(root, path, project, args):
    raw = sys.stdin.buffer.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Shorten the handoff")
    note = json.loads(raw, object_pairs_hook=unique_keys)
    validate_note(note)
    base = note["target"]["base"]
    with update_state("handoff", default=path, strict=True) as state:
        if path.exists():
            old = load(path, project, args.task)
            if args.previous != old["revision"] or base != old["note"]["target"]["base"]:
                raise ValueError("Resume before updating. Keep the original base and current revision")
        elif args.previous is not None:
            raise ValueError("Missing previous note")
        branch, actual = current(root, base)
        if note["target"] != actual:
            raise ValueError("Project changed. Review the current scope before saving")
        revision = secrets.token_hex(32)
        state.update(project=project, task=args.task, branch=branch, note=note, revision=revision)
    return dict(status="saved", task=args.task, revision=revision, target=actual)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", default=".")
    actions = parser.add_subparsers(dest="action", required=True)
    save_command = actions.add_parser("save")
    save_command.add_argument("task")
    save_command.add_argument("--previous", help="Revision from the previous resume")
    actions.add_parser("resume").add_argument("task")
    args = parser.parse_args()
    try:
        root = project_root(args.cwd)
        path, project = location(root, args.task)
        if args.action == "save":
            result = save(root, path, project, args)
        else:
            state = load(path, project, args.task)
            target = state["note"]["target"]
            branch, actual = current(root, target["base"])
            same = target == actual and branch == state["branch"]
            result = dict(state, status="current" if same else "stale", current_target=actual,
                          current_branch=branch, authorizes_actions=False)
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="error", reason=str(exc))))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return int(result["status"] == "stale")


if __name__ == "__main__":
    raise SystemExit(main())
