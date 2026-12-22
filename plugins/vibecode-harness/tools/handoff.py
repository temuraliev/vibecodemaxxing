"""Explicit, local handoffs. Read a short structured note from stdin, never a transcript."""

import argparse
import json
import secrets
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))
import review_scope
from hook_state import update_state
from handoff_state import LIMIT, load, location, validate_note
from scenarios import unique_keys
from verification import git, project_root, review_scope as git_scope


def current(root, base):
    scope = git_scope(root, base)
    branch = review_scope.branch(root, scope["head"], git)
    return branch, review_scope.target(root, scope, git)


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
