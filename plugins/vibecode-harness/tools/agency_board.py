"""Owner-only projections. Never copy raw inputs, evidence, session IDs or free-form results."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from agency_state import REPLIES, require, now
import budget
import operations
from scenarios import fields
from specialist_brief import ROLES

UNBILLED = ("continued", "resolved", "withdrawn")


def expense(case, args, label):
    category = args["category"]
    require(category in ("model", "labor", "other"))
    fields(args, "id", "category", "usd_micros", *(("tokens", "request") if category == "model" else ()))
    key = label(args["id"])
    charges = case.setdefault("expenses", {})
    require(key not in charges or charges[key] == args)
    for name in ("usd_micros", "tokens"):
        amount = args.get(name)
        require(amount is None and (category == "model" or name == "tokens")
                or type(amount) is int and 0 <= amount < 2**53)
    if category == "model":
        request = args["request"]
        require(any(row["request"] == request and row["status"] not in UNBILLED
                    and "usd_micros" not in row for row in case["attempts"]))
        require(not any(k != key and row.get("request") == request for k, row in charges.items()))
    charges[key] = args


def assist(case, args, label):
    fields(args, "id", "kind")
    require(args["kind"] in ("continue", "relay", "repeat"))
    key = label(args["id"])
    row = case.setdefault("assists", {}).setdefault(key, dict(kind=args["kind"], at=now()))
    require(row["kind"] == args["kind"])


def weekly(cases, today):
    start = today - timedelta(days=6)

    def recent(event):
        day = datetime.fromisoformat(event["at"]).astimezone(ZoneInfo("Asia/Tashkent")).date()
        return start <= day <= today

    assistance = [a["kind"] for case in cases for a in case.get("assists", {}).values() if recent(a)]
    closed = [c for c in cases if c["stage"] == "closed" and "technical" in c and "operator" in c
              and any(d["step"] == "assessed" and recent(d) for d in c["decisions"])]
    return dict(start=start.isoformat(), closed=len(closed), manual=len(assistance),
                met=sum(c["effect"]["status"] == "observed_target_met" for c in closed),
                **{k: assistance.count(k) for k in ("continue", "relay", "repeat")})


def known(values):
    entries = [v for v in values if v is not None]
    return sum(entries) if entries else None


def cost(cases):
    bills = []
    calls = []
    for case in cases:
        charges = case.get("expenses", {}).values()
        bills.extend(x for x in charges if x["category"] != "model")
        lookup = {x["request"]: x for x in charges if x["category"] == "model"}
        for row in case["attempts"]:
            if row["status"] not in UNBILLED:
                calls.append(lookup.get(row["request"], row))
    return dict(usd_micros=known(x.get("usd_micros") for x in bills + calls),
                tokens=known(x.get("tokens") for x in calls), attempts=len(calls),
                unpriced=sum(x.get("usd_micros") is None for x in calls),
                missing_tokens=sum(x.get("tokens") is None for x in calls),
                by_category={k: known(x.get("usd_micros") for x in bills if x["category"] == k)
                             for k in ("labor", "other")} | {"model": known(x.get("usd_micros") for x in calls)})


def project(cases, case, label, today):
    rows = []
    engine = case.get("automation", {})
    if case.get("plan"):
        resources = budget.agency(case)
        steps = operations.steps(case) if engine else case["plan"]["steps"]
        for step in steps:
            key = label(step["id"])
            balance = resources["steps"][key]
            role = "qa" if engine.get("steps", {}).get(key, {}).get("review") else step["role"]
            require(role in ROLES)
            pending = case["pending"].get(key)
            state = ("active" if pending else "done" if key in case["completed"] else
                     "failed" if key in case["failures"] else balance["pause"] or
                     ("waiting" if set(step.get("after", [])) - case["completed"].keys() else "open"))
            rows.append(dict(id=key, role=role, state=state, used=balance["used"], limit=resources["attempts"]))
    attention = None
    if case["stage"] in REPLIES:
        attention = "owner"
    elif case["stage"] == "build":
        if engine.get("reason"):
            attention = label(engine["reason"])
        elif case["failures"]:
            attention = "failed"
        elif any(t["state"] in ("no_progress", "budget") for t in rows):
            attention = "budget"
        elif engine.get("state") == "candidate":
            attention = "candidate"
        elif case["pending"] and not engine:
            attention = "reconcile"
    history = [c for c in cases if c.get("project") == case["project"]]
    return dict(tasks=rows, attention=attention, cost=cost(history), current_cost=cost([case]), week=weekly(history, today),
                interventions=sum(len(c["decisions"]) for c in history),
                finished=sum(c["stage"] == "closed" for c in history),
                effect=case.get("effect", {}), effects=[
                    dict(process=label(c["process"]), effect=c["effect"]) for c in history if c.get("effect")])


def report(board):
    template = Path(__file__).with_name("agency-board.html").read_text(encoding="utf-8")
    begin = '<script id="snapshot" type="application/json">'
    start = template.index(begin) + len(begin)
    end = template.index("</script>", start)
    payload = json.dumps(board, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    return template[:start] + payload + template[end:]
