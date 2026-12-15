"""Local decision records, separate from the technical result of running commands.

The reviewer and owner are supplied by a trusted caller. This is not identity verification.
"""

import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import collected
import review_scope

LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}")
COMMIT = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
DIGEST = re.compile(r"[a-f0-9]{64}")
OPEN = {"open", "reopened"}
INPUT = {"id", "task", "author", "reviewer", "target", "previous", "verdict", "findings", "ui", "gaps", "tests"}


def require(condition, message):
    if not condition:
        raise ValueError("Review: " + message)


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value)


def labels(row, *fields):
    require(isinstance(row, dict) and all(matches(LABEL, row.get(f)) for f in fields),
            "expected short identifiers for " + ", ".join(fields))


def validate_findings(row, past, runs):
    """Carry unresolved problems forward. A new review cannot just omit or downgrade them."""
    require(isinstance(row["findings"], list), "expected findings")
    pending = {key for key, f in past.items() if f["status"] in OPEN}
    seen = set()
    for item in row["findings"]:
        fields = {"id", "status", "severity", "reason", "evidence"}
        labels(item, *fields)
        key, status = item["id"], item["status"]
        require(set(item) == fields and key not in seen, "duplicate or invalid finding")
        require(item["severity"] in ("blocking", "minor"), "invalid severity")
        seen.add(key)
        prior = past.get(key)
        proofs = runs.setdefault(key, set())
        if prior is None:
            require(status == "open", "a finding must start open")
        else:
            require(prior["severity"] == item["severity"], "cannot silently change severity")
            if key in pending:
                require(status in ("fixed", "dismissed", prior["status"]), "expected a recheck")
            else:
                require(status == "reopened", "reopen a closed finding explicitly")
            if status != prior["status"]:
                require(item["evidence"] not in proofs, "new recheck evidence required")
        proofs.add(item["evidence"])
        if status in OPEN and item["severity"] == "blocking":
            require(row["verdict"] != "ready", "unresolved blocker " + key)
        past[key] = item
    require(pending <= seen, "unresolved findings missing from follow-up review")


def validate_tests(row):
    changes, tests = row["test_changes"], row["tests"]
    require(isinstance(changes, list) and all(isinstance(s, str) and s for s in changes)
            and len(changes) == len(set(changes)) and isinstance(tests, dict)
            and set(tests) <= set(changes), "unexpected test review")
    if row["verdict"] == "ready":
        require(set(tests) == set(changes), "missing review for a changed test")
    runs = set()
    for case, check in tests.items():
        labels(check, "status")
        if check["status"] == "verified":
            labels(check, "caught", "passed")
            pair = (check["caught"], check["passed"])
            require(set(check) == {"status", "caught", "passed"} and pair[0] != pair[1]
                    and pair not in runs, "distinct negative and positive controls per test required")
            runs.add(pair)
        elif check["status"] == "retired":
            labels(check, "decision", "reason")
            require(set(check) == {"status", "decision", "reason"}, "expected retirement decision")
        else:
            labels(check, "reason")
            require(set(check) == {"status", "reason"} and check["status"] in ("weakened", "unknown")
                    and row["verdict"] != "ready", "unverified test " + case)


def validate_ui(row):
    require(type(row["ui_required"]) is bool and isinstance(row["ui"], list), "invalid UI record")
    pairs, shots = {}, set()
    for case in row["ui"]:
        labels(case, "screen", "device", "action", "expected", "observed", "shot")
        require(set(case) == {"screen", "device", "action", "expected", "observed", "shot", "sha256"}
                and matches(DIGEST, case["sha256"]) and case["shot"].endswith(".png"),
                "expected a local PNG name and hash")
        devices = pairs.setdefault((case["screen"], case["action"], case["expected"]), set())
        require(case["device"] in ("mobile", "desktop") and case["device"] not in devices
                and case["sha256"] not in shots, "duplicate UI observation or invalid device")
        devices.add(case["device"])
        shots.add(case["sha256"])
        if row["verdict"] == "ready":
            require(case["observed"] == case["expected"], "UI result differs from expected")
    if row["verdict"] == "ready" and (row["ui_required"] or pairs):
        require(pairs and all(len(devices) == 2 for devices in pairs.values()),
                "verify the same UI action on mobile and desktop")


def validate_target(target):
    require(isinstance(target, dict) and set(target) == {"base", "head", "snapshot"}
            and all(v == "EMPTY" or matches(COMMIT, v) for v in (target["base"], target["head"]))
            and matches(DIGEST, target["snapshot"]), "invalid review target")


def validate_history(rows):
    require(isinstance(rows, list), "invalid review history")
    ids, last, findings, runs = set(), {}, {}, {}
    for row in rows:
        labels(row, "id", "task", "author", "reviewer", "verdict")
        stored = INPUT | {"at", "test_changes", "ui_required", "returns", "paths"}
        require(set(row) - {"capture_sha256", "requirements"} == stored
                and ("capture_sha256" not in row or collected.digest(row["capture_sha256"]))
                and isinstance(row["paths"], list) and all(matches(DIGEST, v) for v in row["paths"])
                and type(row["returns"]) is int and row["returns"] >= 0
                and type(row["at"]) is int and row["at"] >= 0, "invalid review history entry")
        task = row["task"]
        previous = last.get(task)
        flags = row.get("requirements", [])
        require(isinstance(flags, list) and all(f in ("fix", "high", "ui") for f in flags)
                and flags == sorted(set(flags))
                and (not previous or "requirements" not in previous or
                     ("requirements" in row and set(previous["requirements"]) <= set(flags))),
                "invalid or lost workflow requirements")
        require(row["id"] not in ids and row["previous"] == (previous["id"] if previous else None),
                "duplicate ID or stale review history")
        ids.add(row["id"])
        target = row["target"]
        validate_target(target)
        require(row["verdict"] in ("ready", "blocked", "insufficient-evidence"), "invalid verdict")
        require(isinstance(row["gaps"], list) and all(matches(LABEL, g) for g in row["gaps"])
                and not (row["gaps"] and row["verdict"] == "ready"), "outstanding gaps")
        if previous:
            require(previous["target"]["base"] == target["base"], "task base changed")
            require(not previous["ui_required"] or row["ui_required"], "lost UI requirement")
            if previous["author"] != previous["reviewer"]:
                require(row["author"] != row["reviewer"], "independent recheck required")
        validate_findings(row, findings.setdefault(task, {}), runs.setdefault(task, {}))
        validate_tests(row)
        validate_ui(row)
        last[task] = row
    return last


def read_review(path, root):
    from scenarios import read_local, unique_keys

    path = Path(path).absolute()
    require(not path.is_relative_to(root), "keep the review outside the project")
    try:
        row = json.loads(read_local(path, 512 * 1024), object_pairs_hook=unique_keys)
    except RecursionError as exc:
        raise ValueError("Invalid review JSON") from exc
    require(isinstance(row, dict), "expected a review object")
    require((set(row) - {"capture_sha256"}) | {"ui", "tests"} == INPUT, "unexpected review fields")
    return row


def verify_screens(folder, screens):
    """Validate actual local evidence at ingestion. No browser, uploads or baseline writes."""
    tool = Path(__file__).resolve().parents[1] / "tools/visual.py"
    for case in screens:
        path = folder / case["shot"]
        require(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1,
                "missing or linked UI screenshot")
        proc = subprocess.run([sys.executable, "-I", "-B", str(tool), "inspect", str(path)],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        require(proc.returncode == 0, "invalid UI screenshot")
        require(json.loads(proc.stdout)["sha256"] == case["sha256"], "UI screenshot changed")


def check_layers(scope):
    require(not (scope["staged"] and (scope["unstaged"] or scope["untracked"])),
            "separate staged and local edits before approval")


def returns(task):
    return sum(event.get("result") in ("returned", "escaped") for event in task.get("events", [task]))


def paths(scope):
    return [hashlib.sha256(name.encode("utf-8", "surrogateescape")).hexdigest() for name in scope["files"]]


def target_key(target):
    return target["base"], target["head"], target["snapshot"]


def following_targets(reviews, versions, task=None):
    """Include identical targets, then move forward along each task's reviews."""
    pending = {target_key(v) for v in versions}
    if not pending and not task:
        return set()
    # A successor may already have been reviewed under another name, even
    # earlier in the journal. Build links before following them in either case.
    latest, successors = {}, {}
    for row in reviews:
        name, current = row["task"], target_key(row["target"])
        if name in latest:
            successors.setdefault(latest[name], set()).add(current)
        latest[name] = current
    if task in latest:
        pending.add(latest[task])
    affected = set()
    while pending:
        current = pending.pop()
        affected.add(current)
        pending.update(successors.get(current, set()) - affected)
    return affected


def applies(reviews, versions, target, task):
    """Also check the task's previous work when its next version has no review yet."""
    affected = following_targets(reviews, versions)
    if not affected:
        return False
    if target is not None and target_key(target) in affected:
        return True
    return any(row["task"] == task and target_key(row["target"]) in affected for row in reviews)


def known_ui(state, target, task=None):
    """Standalone reviews carry evidence without creating a workflow binding."""
    rows = state.get("reviews", [])
    versions = [r["target"] for r in rows if r["ui_required"]]
    versions.extend(slot["target"] for slot in state.get("captures", {}).values() if slot["ui"])
    return applies(rows, versions, target, task)


def recorded_requirements(state, name, version=None):
    """Apply recorded decisions without rewriting or binding standalone reviews."""
    rows = state.get("reviews", [])
    flags = {flag for r in rows if r["task"] == name or r["target"] == version
             for flag in r.get("requirements", [])}
    if known_ui(state, version, name):
        flags.add("ui")
    # A decision with no review ID cannot identify a precise working snapshot.
    high = {(task, event["review"]) for task, history in state.get("tasks", {}).items()
            for event in history.get("events", [history]) if event.get("review") and event["risk"] == "high"}
    if high and applies(rows, (r["target"] for r in rows if (r["task"], r["id"]) in high), version, name):
        flags.add("high")
    return flags


def extend_requirements(state, flags, *, version=None, task=None):
    """Only a workflow can establish a binding that requires the original card."""
    reviews = state["reviews"]
    affected = following_targets(reviews, [version] if version else [], task)
    # Replace the list so the journal sees the change. Review evidence is immutable.
    flags = set(flags)
    state["reviews"] = [
        dict(row, requirements=sorted(flags.union(row.get("requirements", []))))
        if target_key(row["target"]) in affected else row for row in reviews
    ]


def submit(root, args, state, scope, git, ui, row):
    missing = {"tests", "ui"} - set(row)
    row.setdefault("tests", {})
    row.setdefault("ui", [])
    require(row["target"] == review_scope.target(root, scope, git), "stale review target")
    check_layers(scope)
    labels(row, "task", "id", "verdict")
    task = row["task"]
    rows = state.get("reviews", [])
    ui = ui or known_ui(state, row["target"], task)
    sticky = state.get("tasks", {}).get(task, {})
    row.update(at=time.time_ns(), returns=returns(sticky), paths=paths(scope),
               test_changes=review_scope.test_changes(root, scope, git),
               ui_required=bool(ui or row["ui"] or sticky.get("ui")))
    collected.bind(root, state, row, missing=missing)
    updated = [*rows, row]
    validate_history(updated)
    if row["verdict"] != "ready":
        verify_screens(Path(args.file).absolute().parent, row["ui"])
    state["reviews"] = updated
    if "requirements" in row:
        # A successful direct import may be the first observation of this
        # version in a stricter workflow. Do not depend on a later Stop.
        flags = set(row["requirements"])
        if row["ui_required"]:
            flags.add("ui")
        if flags:
            extend_requirements(state, flags, version=row["target"])


def admit(root, scope, git, state, key, *, task=None, independent=True, ui=False, owner=None):
    """Apply identical review decisions before merge and product acceptance."""
    check_layers(scope)
    rows = state.get("reviews", [])
    latest = {row["task"]: row for row in rows}
    touched = review_scope.test_changes(root, scope, git)
    target = review_scope.target(root, scope, git)
    ui = ui or known_ui(state, target, task)
    # Keep an unresolved decision visible across a renamed task, without blocking disjoint work.
    changed = set(paths(scope))
    for prior in latest.values():
        if prior["target"]["base"] != target["base"]:
            continue
        if prior["target"] != target and changed.isdisjoint(prior["paths"]):
            continue
        observed = state.get("tasks", {}).get(prior["task"], {})
        require(prior["verdict"] == "ready" and prior["returns"] == returns(observed),
                "outstanding review for related task " + prior["task"])
    if not key and not (independent or ui or touched or task in latest):
        return None
    row = next((r for r in latest.values() if r["id"] == key), None)
    require(row is not None, "missing or superseded review ID")
    require(task is None or row["task"] == task, "review for a different task")
    recorded = state.get("tasks", {}).get(row["task"], {})
    require(row["returns"] == returns(recorded), "task returned after review, recheck required")
    require(row["target"] == target, "stale review target")
    require(row["verdict"] == "ready", "review verdict is " + row["verdict"])
    require(not independent or row["reviewer"] != row["author"], "independent review required")
    require(row["test_changes"] == touched, "changed tests must be reviewed again")
    collected.bind(root, state, row)
    if ui or recorded.get("ui") or row["ui_required"]:
        require(owner is not False, "UI changes need an owner decision")
        require(row["ui_required"] and row["ui"], "missing UI evidence")
    return row
