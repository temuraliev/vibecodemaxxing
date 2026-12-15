"""Local verification metrics and explicit product outcomes. No prompts or code."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path

import collected
import review_evidence
import skill_feedback
from hook_state import update_state

OVERRIDE = "VIBECODE_QUALITY_STATE_FILE"
LABEL = review_evidence.LABEL
RELEASE_STEPS = {
    None: ("deployed",),
    "deployed": ("healthy", "regressed", "rolled-back"),
    "healthy": ("regressed", "rolled-back"),
    "regressed": ("rolled-back", "healthy"),
    "rolled-back": (),
}


def location(root):
    key = hashlib.sha256(os.fsencode(root)).hexdigest()
    return Path(
        os.environ.get(OVERRIDE) or Path.home() / ".local/state/vibecode-harness" / (key + ".json")
    )


def validate_history(state):
    """Validate all sections before reporting or replacing any part of the ledger."""

    def require(condition):
        if not condition:
            raise ValueError("Invalid quality history. Restore a valid copy before writing")

    def identifier(value):
        return isinstance(value, str) and LABEL.fullmatch(value)

    def number(value):
        return type(value) is int and value >= 0

    def event(item):
        require(isinstance(item, dict))
        require(item.get("result") in ("accepted", "returned", "escaped"))
        require(item.get("risk") in ("low", "normal", "high"))
        require(all(identifier(item.get(key)) for key in ("base", "head", "evidence")))
        require(number(item.get("at")) and number(item.get("corrections")))
        require(type(item.get("ui")) is bool)
        # Earlier ledgers did not store the owner's decision. Never infer one.
        if "owner_approved" in item:
            require(type(item["owner_approved"]) is bool)
        if "regression_required" in item:
            require(type(item["regression_required"]) is bool)
        for field in ("issue", "independent_review"):
            require(item.get(field) is None or identifier(item[field]))
        if "review" in item:
            require(identifier(item["review"]) and item["result"] == "accepted")
        skill_feedback.validate_tags(item, item["result"] != "accepted", require, identifier)

    require(isinstance(state, dict) and set(state) <= {
        "runs", "tasks", "links", "releases", "skill_reviews", "reviews", "captures"
    })
    collected.validate_index(state.get("captures", {}), identifier)
    for slot in state.get("captures", {}).values():
        review_evidence.validate_target(slot["target"])
    review_evidence.validate_history(state.get("reviews", []))
    releases = state.get("releases", {})
    require(isinstance(releases, dict))
    for name, release in releases.items():
        require(identifier(name) and isinstance(release, dict))
        require(all(identifier(release.get(k)) for k in ("revision", "signal", "rollback")))
        require(isinstance(release.get("events"), list) and release["events"])
        previous = None
        for item in release["events"]:
            require(isinstance(item, dict) and item.get("status") in RELEASE_STEPS[previous])
            previous = item["status"]
            require(identifier(item.get("evidence")) and number(item.get("at")))
            require(identifier(item.get("issue")) if previous == "regressed" else item.get("issue") is None)
            skill_feedback.validate_tags(item, previous == "regressed", require, identifier)
    runs, tasks, links = state.get("runs", []), state.get("tasks", {}), state.get("links", {})
    require(isinstance(runs, list) and isinstance(tasks, dict) and isinstance(links, dict))
    for run in runs:
        require(isinstance(run, dict) and run.get("status") in ("passed", "failed", "skipped"))
        require(number(run.get("ms")) and number(run.get("at")))
        require(run.get("risk") in (None, "low", "normal", "high"))
    for name, task in tasks.items():
        require(identifier(name))
        event(task)
        require(type(task.get("escaped")) is bool and isinstance(task.get("issues"), dict))
        for issue, when in task["issues"].items():
            require(identifier(issue) and number(when))
        if "events" in task:
            require(isinstance(task["events"], list) and task["events"])
            for entry in task["events"]:
                event(entry)
            # A truncated tail must not let the next update erase the last evidence.
            latest = {k: v for k, v in task.items() if k not in ("events", "issues", "escaped")}
            require(task["events"][-1] == latest)
    for issue, link in links.items():
        require(identifier(issue) and isinstance(link, dict) and number(link.get("at")))
        require(isinstance(link.get("path"), str) and link["path"] and "\0" not in link["path"])
        if "evidence" in link:
            require(identifier(link["evidence"]))
        if "sha256" in link:
            require(isinstance(link["sha256"], str) and re.fullmatch("[0-9a-f]{64}", link["sha256"]))
    skill_feedback.validate_reviews(state, require, identifier, number)


@contextmanager
def edit(root):
    with update_state("quality", OVERRIDE, default=location(root), strict=True) as state:
        validate_history(state)
        yield state
        validate_history(state)


def record_check(root, result, duration_ms):
    if os.environ.get("VIBECODE_QUALITY_LOG") == "0":
        return
    try:
        with edit(root) as state:
            state["runs"] = (
                state.get("runs", [])
                + [
                    {
                        "at": int(time.time()),
                        "status": result["status"],
                        "ms": duration_ms,
                        "risk": result.get("review", {}).get("risk"),
                    }
                ]
            )[-200:]
    except (OSError, ValueError, TypeError):
        result["warning"] = "Could not record local verification metrics"


def read(root):
    try:
        state = json.loads(location(root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise ValueError("Invalid quality history. Check the local JSON file") from exc
    validate_history(state)
    return state


def test_path(root, filename):
    path = root / filename
    if not re.search(
        r"^(?:test_.+|.+_test)\.py$|(?:^|[._-])(?:test|spec|e2e)(?:[._-].*)?\.[cm]?[jt]sx?$",
        path.name,
        re.IGNORECASE,
    ):
        return False
    return (
        not Path(filename).is_absolute()
        and ".." not in Path(filename).parts
        and path.resolve() == path
        and path.is_file()
        and path.stat().st_size > 0
    )


def test_digest(root, filename):
    """Content changes invalidate a run even when the path still exists."""
    try:
        if test_path(root, filename):
            digest = hashlib.sha256()
            with (root / filename).open("rb") as stream:
                for block in iter(lambda: stream.read(65536), b""):
                    digest.update(block)
            return digest.hexdigest()
    except (OSError, RuntimeError):
        pass
    return None


def lessons(root, state):
    issues = defaultdict(list)
    for task in state.get("tasks", {}).values():
        for issue, when in task.get("issues", {}).items():
            issues[issue].append(when)
    incidents = defaultdict(list)
    for release in state.get("releases", {}).values():
        for event in release["events"]:
            if event["status"] == "regressed":
                incidents[event["issue"]].append(event["at"])
    result = []
    for issue in sorted(set(issues) | set(incidents)):
        times = issues[issue]
        if len(times) < 2 and not incidents[issue]:
            continue
        link = state.get("links", {}).get(issue)
        action = "add regression test"
        if link:
            valid = (
                link.get("evidence") and link.get("sha256")
                and link["at"] >= max(times + incidents[issue])
                and link["sha256"] == test_digest(root, link["path"])
            )
            action = "linked" if valid else "revisit test"
        result.append(
            {
                "issue": issue,
                "tasks": len(times),
                "incidents": len(incidents[issue]),
                "action": action,
                "test": link["path"] if link else None,
            }
        )
    return result


def report(root):
    state = read(root)
    tasks = state.get("tasks", {}).values()
    runs = state.get("runs", [])
    checks = Counter(run["status"] for run in runs)
    releases = state.get("releases", {})
    by_status = defaultdict(list)
    for name, release in releases.items():
        by_status[release["events"][-1]["status"]].append(name)
    return {
        "releases": {
            "open": {name: {key: releases[name][key] for key in ("revision", "signal", "rollback")}
                     for name in by_status["deployed"] + by_status["regressed"]},
            "pending": sorted(by_status["deployed"]),
            "regressed": sorted(by_status["regressed"]),
            "healthy": len(by_status["healthy"]),
            "rolled_back": len(by_status["rolled-back"]),
            "incidents": sum(e["status"] == "regressed" for r in releases.values() for e in r["events"]),
        },
        "checks": {name: checks[name] for name in ("passed", "failed", "skipped")},
        "total_ms": sum(run["ms"] for run in runs),
        "tasks": len(tasks),
        "accepted": sum(t["result"] == "accepted" for t in tasks),
        "first_pass": sum(
            t["result"] == "accepted" and not t["corrections"] and not t["issues"] for t in tasks
        ),
        "escaped": sum(t["escaped"] for t in tasks),
        "corrections": sum(t["corrections"] for t in tasks),
        "lessons": lessons(root, state),
        "reviews": state.get("reviews", []),
        "captures": state.get("captures", {}),
        "skill_proposals": skill_feedback.proposals(state),
        "skill_reviews": state.get("skill_reviews", []),
    }


def label(value):
    if not LABEL.fullmatch(value):
        raise ValueError("Use a short identifier without private details")
    return value


def observe(root, args):
    """Record supplied evidence only. No deployment, network calls or automatic rollback."""
    with edit(root) as state:
        releases = dict(state.get("releases", {}))
        current = releases.get(args.release)
        previous = current["events"][-1]["status"] if current else None
        if args.status not in RELEASE_STEPS[previous]:
            raise ValueError(f"Invalid release transition from {previous} to {args.status}")
        if (args.status == "regressed") != bool(args.issue):
            raise ValueError("Supply --issue only for a confirmed regression")
        if current is None:
            if not (args.revision and args.signal and args.rollback):
                raise ValueError("Supply release revision, observation signal and rollback reference")
            current = {"revision": args.revision, "signal": args.signal, "rollback": args.rollback,
                       "events": []}
        elif args.revision or args.signal or args.rollback:
            raise ValueError("Release metadata is fixed at deployment")
        event = {"status": args.status, "at": time.time_ns(), "evidence": args.evidence,
                 "issue": args.issue,
                 **skill_feedback.attribution(state, args, args.status == "regressed", label)}
        releases[args.release] = {**current, "events": [*current["events"], event]}
        state["releases"] = releases


@contextmanager
def outcome_scope(root, base, name, action):
    import progress
    import review_scope as subjects
    from verification import git, review_scope

    with edit(root) as state:
        scope = review_scope(root, base)
        version = subjects.target(root, scope, git) if action else None
        with progress.review_binding(root, name, state, scope, version, action) as card:
            yield state, scope, card, version


def record(root, args):
    import completion
    import progress
    from decision import assess
    from verification import git, scope_review

    if args.review and args.result != "accepted":
        raise ValueError("Use --review with accepted outcomes only")
    if args.corrections < 0:
        raise ValueError("Corrections cannot be negative")
    if args.result != "accepted" and not args.issue:
        raise ValueError("Provide the recurring issue identifier")
    accepting = args.result == "accepted"
    with outcome_scope(root, args.base, args.task, "accept" if accepting else None) as context:
        state, scope, card, version = context
        review = scope_review(root, scope, ui_impact=args.ui_impact)
        tasks = dict(state.get("tasks", {}))
        previous = tasks.get(args.task, {})
        high, ui, fix = completion.requirements(card, state, args.task, review, version=version)
        risk = "high" if high or args.high_risk else review["risk"]
        receipt = None
        if accepting:
            decision = assess(root, scope, git, explicit=args.decision)
            if decision and decision["errors"]:
                raise ValueError("Decision evidence: " + " / ".join(decision["errors"]))
            if risk == "high" and not args.independent_review:
                raise ValueError(
                    "Independent review evidence is required for a high-risk acceptance"
                )
            if ui and not args.owner_approved:
                raise ValueError("UI acceptance needs an owner decision")
            if card and not (args.independent_review or args.review):
                raise ValueError("Supply the current workflow review ID")
            receipt = review_evidence.admit(
                root, scope, git, state, args.independent_review or args.review, task=args.task,
                independent=risk == "high" or bool(args.independent_review), ui=ui, owner=args.owner_approved,
            )
            if receipt:
                ui = ui or receipt["ui_required"]
            if card:
                progress.require_checked(root, card, receipt, ui, fix)
        if args.corrections < previous.get("corrections", 0):
            raise ValueError("Report cumulative corrections for this task")
        issues = dict(previous.get("issues", {}))
        if args.issue:
            issues[args.issue] = time.time_ns()
        event = {
            "head": scope["head"],
            "base": scope["base"],
            "risk": risk,
            "result": args.result,
            "evidence": label(args.evidence),
            "ui": ui,
            **({"regression_required": True} if fix else {}),
            "independent_review": label(args.independent_review)
            if args.independent_review
            else None,
            "corrections": args.corrections,
            "owner_approved": args.owner_approved,
            "issue": args.issue,
            "at": int(time.time()),
            **({"review": receipt["id"]} if receipt else {}),
            **skill_feedback.attribution(state, args, args.result != "accepted", label),
        }
        # Preserve the last known event when upgrading a pre-history task.
        events = previous.get("events", [previous] if previous else [])
        tasks[args.task] = {
            **event,
            "events": [*events, event],
            "issues": issues,
            "escaped": args.result == "escaped" or previous.get("escaped", False),
        }
        state["tasks"] = tasks


def import_review(root, args):
    """Augment a trusted decision locally. The submitter cannot supply or remove workflow flags."""
    import completion
    from verification import git, scope_review

    row = review_evidence.read_review(args.file, root)
    review_evidence.labels(row, "task")
    name = row["task"]
    with outcome_scope(root, args.base, name, "import") as (state, scope, card, version):
        if card:
            row["requirements"] = completion.workflow_flags(card, state, version=version)
        elif any("requirements" in r and (r["task"] == name or r["target"] == version)
                 for r in state.get("reviews", [])):
            row["requirements"] = sorted(review_evidence.recorded_requirements(state, name, version))
        ui = scope_review(root, scope, ui_impact=args.ui_impact)["ui"]
        review_evidence.submit(root, args, state, scope, git, ui, row)


def main():
    from verification import project_root

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", default=".")
    mode = parser.add_subparsers(dest="action", required=True)
    mode.add_parser("report")
    approval = mode.add_parser("review", help="Import a trusted local review of this snapshot")
    approval.add_argument("file")
    approval.add_argument("--base", required=True)
    approval.add_argument("--ui-impact", action="store_true")
    release = mode.add_parser("release", help="Record a confirmed release observation locally")
    release.add_argument("release", type=label)
    release.add_argument("status", choices=[k for k in RELEASE_STEPS if k])
    for flag in ("revision", "signal", "rollback", "issue", "evidence"):
        release.add_argument("--" + flag, type=label, required=flag == "evidence")
    add = mode.add_parser("record")
    add.add_argument("task", type=label)
    add.add_argument("result", choices=["accepted", "returned", "escaped"])
    add.add_argument("--base", required=True)
    add.add_argument("--decision")
    add.add_argument("--corrections", type=int, required=True)
    add.add_argument("--evidence", required=True)
    evidence = add.add_mutually_exclusive_group()
    evidence.add_argument("--independent-review")
    evidence.add_argument("--review", type=label, help="Local review ID when self-review is sufficient")
    add.add_argument("--high-risk", action="store_true")
    add.add_argument("--ui-impact", action="store_true", help="Record a user-visible UI change")
    add.add_argument("--owner-approved", action="store_true")
    add.add_argument("--issue", type=label)
    for command in (add, release):
        command.add_argument("--skill", help="Common skill actually used on this task")
        command.add_argument("--gap", help="Confirmed omission — " + ", ".join(skill_feedback.GAPS))
    review = mode.add_parser("skill-review", help="Log an explicit decision without changing skill files")
    review.add_argument("proposal", type=label)
    review.add_argument("outcome", choices=("applied", "dismissed"))
    for flag in ("evidence", "example", "before-run", "after-run"):
        review.add_argument("--" + flag, type=label, required=flag == "evidence")
    review.add_argument("--owner-approved", action="store_true")
    link = mode.add_parser("link")
    link.add_argument("issue", type=label)
    link.add_argument("test")
    link.add_argument("--evidence", help="Identifier of a normal suite run that included the test")
    args = parser.parse_args()
    try:
        root = project_root(args.cwd)
        if args.action == "review":
            import_review(root, args)
        if args.action == "release":
            observe(root, args)
        if args.action == "record":
            record(root, args)
        if args.action == "skill-review":
            with edit(root) as state:
                skill_feedback.resolve(state, args)
        if args.action == "link":
            digest = test_digest(root, args.test)
            if not digest:
                raise ValueError("Expected a test file inside the project")
            if not args.evidence:
                raise ValueError("Confirm the test ran in the regular suite with --evidence RUN_ID")
            with edit(root) as state:
                if args.issue not in {row["issue"] for row in lessons(root, state)}:
                    raise ValueError("Need the same issue on two distinct tasks or a release incident")
                state["links"] = {
                    **state.get("links", {}),
                    args.issue: {
                        "path": args.test,
                        "sha256": digest,
                        "at": time.time_ns(),
                        "evidence": label(args.evidence),
                    },
                }
        print(json.dumps(report(root), ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
