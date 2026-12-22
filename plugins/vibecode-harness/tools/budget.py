"""Pure admission policy. Call while holding the relevant journal lock."""
from collections import defaultdict

PROFILES = {"light": (2, "low"), "standard": (4, "medium"), "complex": (6, "high")}
PARALLEL = 2


def limits(config):
    if not isinstance(config, dict) or config.keys() - {"size", "parallel", "attempts"}:
        raise ValueError("Invalid resource limits")
    size = config.get("size", "standard")
    maximum, effort = PROFILES[size]
    parallel, attempts = config.get("parallel", PARALLEL), config.get("attempts", maximum)
    if not (type(parallel) is int and 1 <= parallel <= PARALLEL
            and type(attempts) is int and 1 <= attempts <= maximum):
        raise ValueError("Invalid resource limits")
    return dict(size=size, effort=effort, parallel=parallel, attempts=attempts)


def balance(limit, results, active):
    """Results in completion order. Two failures latch even if a late success arrives."""
    used = len(results) + active
    failed = [status != "completed" for status in results]
    stalled = any(a and b for a, b in zip(failed, failed[1:]))
    pause = "no_progress" if stalled else "budget" if used >= limit else None
    return dict(used=used, remaining=max(0, limit - used), pause=pause)


def agency(case):
    policy = limits(case["plan"].get("resources", {}))
    results = defaultdict(list)
    for entry in case["attempts"][case.get("budget_start", 0):]:
        if entry["status"] not in ("resolved", "continued"):
            results[entry["id"]].append(entry["status"])
    active = len(case["pending"])
    steps = {}
    keys = [step["id"] for step in case["plan"]["steps"]]
    if "automation" in case["plan"]:
        keys.append("integrate")
    for key in keys:
        steps[key] = balance(policy["attempts"], results[key], int(key in case["pending"]))
    return dict(policy, active=active, free=max(0, policy["parallel"] - active), steps=steps)
