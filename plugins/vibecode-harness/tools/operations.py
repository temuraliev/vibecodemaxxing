"""Policy and durable transitions for opted-in, bounded implementation plans."""
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import PurePosixPath

from agency_state import now, require, signature, safe_path, workspace
from hook_state import fcntl
import agency_context
import budget
import specialist_brief

FINAL = "integrate"
# Claude reads these files as rules from the copy it may edit.
RULES = ("AGENTS.md", "CLAUDE.md")


@contextmanager
def lease(root):
    path = safe_path(root, workspace(root)).with_suffix(".worker")
    require(fcntl and path.resolve() == path and (not path.exists() or path.is_file() and path.stat().st_nlink == 1))
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def brief(data, case, plan, step, role):
    selected = agency_context.material(data, plan, step)
    if role != "engineer":
        selected.update(role="qa", access="read")
    packet = dict(project=case["project"], topic=case["process"], goal=plan["scope"])
    client = "claude" if "claude" in plan["automation"]["adapters"] else "codex"
    message = specialist_brief.brief(packet, selected, client)["message"]
    require(len(message.encode()) <= 6144)
    return message


def validate(data, case, plan):
    config = plan["automation"]
    require(isinstance(config, dict) and set(config) == {"paths", "adapters", "interval"})
    require(not plan["new_ui"] and 1 <= len(plan["steps"]) <= 20)
    adapters = config["adapters"]
    require(isinstance(adapters, dict)
            and set(adapters) in ({"engineer", "check", "qa"}, {"codex", "check"}, {"claude", "check"})
            and all(re.fullmatch("[a-f0-9]{64}", digest) for digest in adapters.values())
            and len(set(adapters.values())) == len(adapters))
    interval = config["interval"]
    require(type(interval) is int and (interval == 0 or 60 <= interval <= 604800))
    paths = config["paths"]
    require(isinstance(paths, dict) and set(paths) == {s["id"] for s in plan["steps"]})
    require(budget.limits(plan.get("resources", {}))["attempts"] >= 2)
    # Validate generated reviewer assignments before the first billable attempt.
    for step in [*plan["steps"], integration(plan)]:
        brief(data, case, plan, step, "qa")
    seen = set()
    for step in plan["steps"]:
        key = step["id"]
        require(key != FINAL and step.get("access") == "edit" and step["role"] in
                ("engineering", "debug", "react") and step.get("dialogue", "architect") == "architect")
        require(isinstance(paths[key], list) and 1 <= len(paths[key]) <= 64)
        require(agency_context.size(paths[key]) <= 4096)
        for name in paths[key]:
            require(isinstance(name, str) and len(name) <= 256
                    and all(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", part) for part in name.split("/")))
            path = PurePosixPath(name)
            require("claude" not in adapters or path.name not in RULES)
            require(path not in seen and not seen.intersection(path.parents)
                    and all(path not in other.parents for other in seen))
            seen.add(path)


def approval(case):
    # Reapproving even the identical plan does not reactivate an old service.
    return signature([case["approved"], case["created"], case["origin"], case["decisions"][-1]])


def integration(plan):
    return dict(id=FINAL, after=[s["id"] for s in plan["steps"]], role="qa",
                task="Проверь собранную версию", accept=plan["quality"])


def steps(case):
    return [*case["plan"]["steps"], integration(case["plan"])]


def available(case):
    resources = budget.agency(case)
    ready = []
    for step in steps(case):
        key = step["id"]
        if key in case["completed"] or key in case["pending"]:
            continue
        if all(k in case["completed"] for k in step.get("after", [])):
            ready.append((step, resources["steps"][key]["pause"]))
    return ready[:resources["free"]]


def block(case, reason, cause=None):
    """Keep the attempt behind a stop. A neighbour may finish later."""
    engine = case["automation"]
    for key in ("head", "cause"):
        engine.pop(key, None)
    engine.update(state="blocked", reason=reason)
    if cause:
        engine["cause"] = {k: cause.get(k) for k in ("id", "role", "decision", "summary")}
    case["updated"] = now()


def reconcile(case, request, evidence):
    """The coordinator verified that this run ended. Never infer success or retry."""
    require(case["stage"] == "build")
    key = next((k for k, item in case["pending"].items() if item["request"] == request), None)
    require(key is not None)
    case["pending"].pop(key)
    case["attempts"].append(dict(id=key, request=request, status="interrupted", at=now(), evidence=evidence))
    block(case, "replan")


def check_now(case, event):
    engine = case["automation"]
    require(case["stage"] == "build" and engine["state"] == "candidate")
    if event not in engine["events"]:
        require(len(engine["events"]) < 1024)
        engine["events"].append(event)
        engine["check_due"] = True


def due(case):
    engine = case["automation"]
    period = case["plan"]["automation"]["interval"]
    return engine.get("check_due") or (period and engine["checked"] + period <= time.time())


def reserve(data, case, *, probe):
    """Hold the journal lock through admission. A local probe is not a model attempt."""
    engine = case["automation"]
    if case["pending"]:
        block(case, "uncertain")
    if engine["state"] == "blocked":
        return []
    agency_context.check_memory(data, case["plan"])
    if engine["state"] == "candidate":
        if not due(case):
            return []
        engine["check_due"] = False
        rows = [(steps(case)[-1], None)]
    else:
        rows = available(case)
    jobs = []
    for step, pause in rows:
        key = step["id"]
        if pause:
            block(case, pause, next((a for a in reversed(case["attempts"]) if a["id"] == key), None))
            return []
        current = engine["steps"].get(key, {})
        deps = [case["completed"][k]["evidence"] for k in step.get("after", [])]
        role = "qa" if key == FINAL or current.get("review") else "engineer"
        if engine["state"] == "candidate":
            role = "monitor"
        message = brief(data, case, case["plan"], step, role)
        request = "local-" + secrets.token_hex(16)
        jobs.append(dict(id=key, role=role, request=request, brief=message, base=case["origin"]["head"],
                         exclude=case["plan"]["exclude"], quality=case["plan"]["quality"],
                         paths=case["plan"]["automation"]["paths"].get(key, []),
                         feedback=current.get("feedback"), version=current.get("head"), dependencies=deps))
    require(all(agency_context.size(dict(job, version="0" * 64)) <= 16384 for job in jobs))
    if any(j["role"] != "monitor" for j in jobs):
        reason = probe()
        if reason:
            block(case, reason)
            return []
    for job in jobs:
        request = job["request"]
        case["pending"][job["id"]] = dict(request=request, thread="local", run=request,
                                          role=job["role"], at=now())
    if jobs:
        case["updated"] = now()
    return jobs


def finish(case, job, outcome):
    """Persist the receipt, new version and subsequent action in one transaction."""
    engine = case["automation"]
    key, role = job["id"], job["role"]
    require(case["pending"][key]["request"] == job["request"])
    if outcome is None:
        block(case, "uncertain")
        return
    del case["pending"][key]
    case["updated"] = now()
    if role == "monitor":
        engine.update(checked=time.time(), checks=engine["checks"] + 1)
        if outcome["decision"] != "ready":
            block(case, "monitor_failed")
        return
    good = outcome["decision"] == "ready"
    entry = dict(outcome, id=key, role=role, request=job["request"], at=now(),
                 status="completed" if good else "failed")
    case["attempts"].append(entry)
    # A refused neighbour is only a pause. Its accepted work must survive the retry.
    if engine["state"] == "blocked" and engine["reason"] != "claude_unavailable":
        return
    if outcome["decision"] == "unavailable":
        block(case, budget.agency(case)["steps"][key]["pause"] or "claude_unavailable", entry)
        return
    current = engine["steps"].setdefault(key, {})
    current.update(head=entry["evidence"], review=False)
    if not good:
        if outcome["decision"] == "fix" and key != FINAL:
            current.update(feedback=entry["summary"])
        else:
            block(case, "review_required", entry)
    elif role == "engineer":
        current.update(review=True)
    else:
        case["completed"][key] = entry
        if key == FINAL:
            engine.update(state="candidate", head=entry["evidence"], checked=time.time(), checks=1)


def status(case):
    engine = case["automation"]
    result = {k: engine[k] for k in ("state", "reason", "head", "checks") if k in engine}
    return result


def notice(case):
    """One message per stop. Repeated checks of the same ready build do not start another."""
    engine = case["automation"]
    if engine["state"] not in ("blocked", "candidate"):
        return None
    key = signature([approval(case), engine["state"], engine.get("reason"), len(case["attempts"])])[:16]
    if engine.get("notice", {}).get("key") != key:
        engine["notice"] = dict(key=key, tries=0, sent=False)
    return engine["notice"]


def queue(case, pending):
    engine = case["automation"]
    ready = [step["id"] for step, hold in available(case) if not hold] if engine["state"] == "running" else []
    return dict(ready=ready, pending=pending, failures={}, completed=case["completed"],
                reconcile=engine.get("reason") == "uncertain", resources=budget.agency(case))
