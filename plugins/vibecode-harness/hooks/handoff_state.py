"""Shared validation for a short private note and the receiver's confirmation."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path

from hook_state import update_state
from quality import label
from review_evidence import COMMIT, DIGEST
from scenarios import fields, read_local, text, unique_keys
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


def load(path, project, task):
    state = json.loads(read_local(path, LIMIT * 2), object_pairs_hook=unique_keys)
    fields(state, "project", "task", "branch", "revision", "note")
    if (state["project"] != project or state["task"] != task
            or not DIGEST.fullmatch(text(state["revision"]))):
        raise ValueError("Wrong project, task or revision")
    text(state["branch"])
    validate_note(state["note"])
    return state


@contextmanager
def locked(root, task):
    """Keep the saved revision stable through the commit of a transfer."""
    path, project = location(root, task)
    # Validate type and size before the state helper parses a complete file.
    read_local(path, LIMIT * 2)
    with update_state("handoff", default=path, strict=True):
        yield load(path, project, task)


def request(row, view, note, receiver, journal):
    """Bind the whole card, review state and record without storing the text a second time."""
    if (note["note"]["target"] != {k: row["current"][k] for k in ("base", "head", "snapshot")}
            or note["branch"] != row["current"]["branch"] or note["note"]["intent"] != row["intent"]
            or view.get("review_status") == "unavailable" or row.get("checking") or row.get("run")):
        raise ValueError("Check the handoff, workflow and outstanding checks")
    card = {k: v for k, v in row.items() if k != "handoff"}
    # review_id in the readiness view names only an admissible approval. Two
    # successive rejections can have the same view and different blockers.
    name = view["review_task"]
    latest = next((r for r in reversed(journal.get("reviews", [])) if r["task"] == name), None)
    evidence = [latest, journal.get("tasks", {}).get(name), journal.get("captures", {}).get(name)]
    payload = json.dumps([card, view, note, evidence], sort_keys=True).encode()
    return dict(receiver=receiver, fingerprint=hashlib.sha256(payload).hexdigest())
