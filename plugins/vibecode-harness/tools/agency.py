"""Local client workflow. Only the authorized main chat can use T3 for delivery."""
import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import secrets
import sys
from zoneinfo import ZoneInfo

PLUGIN = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PLUGIN / "hooks"), str(PLUGIN / "tools"),
                str(PLUGIN / "skills/business-analyst/scripts")]
import agency_state as state
import agency_context
import agency_board
from agency_state import advance, now, require
import budget
import compare
import operations
import progress
from scenarios import fields, read_local, unique_keys
import specialist_brief
from verification import project_root


def label(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_:.\-]{0,95}", value))
    return value


def t3_id(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:%-]{0,255}", value))
    return value


def line(value):
    value = specialist_brief.line(value)
    require(len(value) <= 400 and value.casefold() not in ("?", "-", "...", "todo", "tbd"))
    return value


def follow_up(row):
    require(date.fromisoformat(row["due"]).isoformat() == row["due"])
    return dict(next=line(row["next"]), owner=label(row["owner"]), due=row["due"])


def commitments(data, case, command, args):
    if command == "settle":
        fields(args, "id", "evidence")
        key = args["id"]
        require(type(key) is int and 0 < key <= len(data["promises"]))
        item = data["promises"][key - 1]
        require("done" not in item)
        item.update(done=now(), evidence=line(args["evidence"]))
        return
    fields(args, "next", "owner", "due")
    item = follow_up(args)
    if command == "follow-up":
        case["follow_up"] = item
    else:
        data["promises"].append(dict(item, id=len(data["promises"]) + 1, process=case["process"]))


def board(root):
    """Only the physical harness workspace can request the owner's minimized view."""
    require(root == PLUGIN.parents[1])
    today = datetime.now(ZoneInfo("Asia/Tashkent")).date().isoformat()
    items, unavailable = [], 0
    folder = Path.home() / state.BASE
    require(folder.resolve() == folder and not folder.is_relative_to(root))
    for path in folder.glob("*.json"):
        try:
            require(re.fullmatch(r"[a-f0-9]{64}", path.stem))
            entry = json.loads(read_local(state.safe_path(root, path.stem), state.LIMIT), object_pairs_hook=unique_keys)
            state.validate(entry, path.stem)
            case = next((c for c in reversed(entry["cases"]) if c["process"]), None)
            if not case:
                continue
            due = [follow_up(p) | {"process": label(p["process"])} for p in entry["promises"] if "done" not in p]
            if case["stage"] not in ("closed", "cancelled"):
                due.append(follow_up(case["follow_up"]) | {"process": label(case["process"])})
            due.sort(key=lambda p: p["due"])
            item = dict(project=label(case["project"]), stage=case["stage"], process=label(case["process"]),
                        waiting=len(case["pending"]), failures=len(case["failures"]), obligations=due, deadline="none")
            if due:
                nearest = due[0]["due"]
                item.update(due=nearest, next=due[0]["next"], owner=due[0]["owner"],
                            deadline="overdue" if nearest < today else "today" if nearest == today else "upcoming")
            item.update(agency_board.project(entry["cases"], case, label, date.fromisoformat(today)))
            items.append(item)
        except (*progress.ERRORS, IndexError, AttributeError):
            unavailable += 1
    items.sort(key=lambda row: (row.get("due", "9999-12-31"), row["project"]))
    return dict(as_of=today, time_zone="Asia/Tashkent", items=items, unavailable=unavailable)


def start(data, actor, args):
    fields(args, "project", "process", "space", "next", "owner", "due")
    case = data["cases"][-1] if data["cases"] else None
    if not case or case["stage"] != "setup":
        case = state.intake(data, actor)
    require(case["actor"] == actor and case["project"] in (None, args["project"]))
    require(all(c.get("space", args["space"]) == args["space"] for c in data["cases"]))
    case.update(project=label(args["project"]), process=label(args["process"]), space=t3_id(args["space"]),
                follow_up=follow_up(args))
    advance(case, "discovery")


def propose(data, case, plan):
    require(case["stage"] in ("discovery", "approval", "build") and not case["pending"] and not case["failures"])
    baseline = plan.pop("baseline", None)
    manual = "indicator" in plan
    fields(plan, "scope", "exclude", "quality", "fallback", "protocol", "method", "cohort",
           "min_cases", "new_ui", "steps", *(("indicator", "target") if manual else ("target_seconds",)),
           *(key for key in ("resources", "memory", "automation") if key in plan))
    budget.limits(plan.get("resources", {}))
    for key in ("scope", "exclude", "quality", "fallback", "protocol"):
        line(plan[key])
    for key in ("method", "cohort"):
        label(plan[key])
    compare.count(plan["min_cases"], 1)
    if manual:
        require(baseline is None)
        line(plan["indicator"])
        line(plan["target"])
    else:
        compare.count(plan["target_seconds"])
    if baseline is not None:
        check_dimensions(case, plan, baseline)
        compare.window(baseline)
        plan["baseline"] = baseline
    require(type(plan["new_ui"]) is bool and isinstance(plan["steps"], list))
    if plan["steps"]:
        require(all(isinstance(item, dict) and not {"ref", "state", "hold"}.intersection(item)
                    for item in plan["steps"]))
        specialist_brief.prepare(dict(project=case["project"], topic=case["process"],
                                      goal=plan["scope"], steps=plan["steps"]), "codex")
    agency_context.validate(data, case, plan)
    if "automation" in plan:
        operations.validate(data, case, plan)
        case["automation"] = dict(steps={}, state="running", events=[])
    else:
        case.pop("automation", None)
    if "plan" in case:
        case.setdefault("superseded", []).append(dict(plan=case.pop("plan"), results=case["completed"]))
    case.pop("approved", None)
    case.pop("workflow", None)
    # Keep prior receipts for reconciliation. Only the next approved plan can use this window.
    case.update(plan=plan, completed={}, budget_start=len(case["attempts"]))
    advance(case, "approval")


def technical(root, data, case, args):
    plan = case["plan"]
    agency_context.check_memory(data, plan)
    require(case["stage"] == "build" and not case["pending"]
            and all(s["id"] in case["completed"] for s in plan["steps"]))
    fields(args, "evidence")
    evidence = line(args["evidence"])
    version = progress.stamp(root)
    if "automation" in plan:
        engine = case["automation"]
        require(engine["state"] == "candidate" and engine["head"] == version["head"]
                and version["snapshot"] == case["origin"]["snapshot"] and not operations.due(case))
    if version != case["origin"] or plan["new_ui"] or any(s.get("access") == "edit" for s in plan["steps"]):
        with progress.transaction(root) as (_, tasks):
            row = tasks[evidence]
            require(evidence == case.get("workflow", evidence)
                    and row.get("closed") and row["current"] == progress.inspect(root, row)
                    and row["origin"]["snapshot"] == case["origin"]["snapshot"]
                    and row["origin"]["head"] == case["origin"]["head"]
                    and (not plan["new_ui"] or (row["intent"] == "new-ui" and row["reference"])),
                    "Проверь завершённую техническую задачу и её версию")
    case.update(technical=dict(evidence=evidence, at=now(), version=version))
    advance(case, "ready")


def check_dimensions(case, plan, row):
    expected = dict(project=case["project"], process=case["process"], cohort=plan["cohort"], method=plan["method"])
    require(isinstance(row, dict) and expected.items() <= row.items(),
            "Замер не соответствует согласованному процессу")


def measure(case, args):
    require(case["stage"] == "measurement")
    plan = case["plan"]
    if "indicator" in plan:
        fields(args, "project", "process", "method", "cohort", "before", "after", "source", "limits")
        check_dimensions(case, plan, args)
        for value in args.values():
            line(value)
        case.update(effect=dict(status="manual_review"), measurements=args)
        advance(case, "assessed")
        return
    fields(args, "before", "after")
    if "baseline" in plan:
        require(args["before"] is None or args["before"] == plan["baseline"])
        args["before"] = plan["baseline"]
    for row in args.values():
        if row is not None:
            check_dimensions(case, plan, row)
    effect = compare.compare(dict(args, min_cases=plan["min_cases"], target_seconds=plan["target_seconds"]))
    case.update(effect=effect, measurements=args)
    if effect["status"] != "insufficient":
        advance(case, "assessed")


def ui_proof(root, case, key):
    with progress.transaction(root) as (_, tasks):
        row = tasks[key]
        require(row["intent"] == "new-ui" and
                all(row["origin"][k] == case["origin"][k] for k in ("head", "snapshot", "branch")))
        require(progress.inspect(root, row) == row["current"], "Проверь актуальность технического этапа")
        proof = {}
        if row["choice"]:
            proof["choice_ref"] = key
        if row["reference"]:
            proof["reference_ref"] = row["reference"]
        return proof


def assignments(root, case, client):
    """Derive the next briefs from the approved plan. Stored results supply dependencies."""
    plan = case["plan"]
    if not plan["steps"] or case["failures"]:
        return []
    proof = dict(scope_ref=case["approved"], measure_ref=case["approved"], new_ui=plan["new_ui"])
    if "workflow" in case:
        proof.update(ui_proof(root, case, case["workflow"]))
    resources = budget.agency(case)
    memory = state.read(root) if plan.get("memory") else None
    steps = []
    for spec in plan["steps"]:
        step = agency_context.material(memory, plan, spec) if memory else dict(spec)
        key = step["id"]
        if key in case["completed"]:
            step.update(state="done", ref=case["completed"][key]["evidence"])
        elif key in case["pending"]:
            step.update(state="active", ref=case["pending"][key]["request"])
        elif resources["steps"][key]["pause"]:
            step["hold"] = resources["steps"][key]["pause"]
        steps.append(step)
    packet = dict(project=case["project"], topic=case["process"], goal=plan["scope"],
                  engagement=proof, steps=steps)
    ready = specialist_brief.prepare(packet, client)["ready"]
    return ready if resources["free"] else []


def coordinate(root, case, command, args):
    require(case["stage"] == "build")
    require("automation" not in case["plan"])
    if command == "workflow":
        fields(args, "workflow")
        require(case["plan"]["new_ui"] and "workflow" not in case)
        ui_proof(root, case, args["workflow"])
        case["workflow"] = args["workflow"]
        return
    key = args["id"]
    pending = case["pending"]
    if command == "resolve":
        fields(args, "id", "request", "evidence")
        require(case["failures"][key]["request"] == args["request"])
        case["attempts"].append(dict(id=key, request=args["request"], status="resolved",
                                     at=now(), evidence=line(args["evidence"])))
        del case["failures"][key]
        return
    if command == "reserve":
        fields(args, "id", "client")
        require(args["client"] in specialist_brief.CLIENTS and not case["failures"])
        # A retry returns the saved bytes only while the UI milestone still holds.
        eligible = assignments(root, case, args["client"])
        if key not in pending:
            ready = {item["id"]: item for item in eligible}
            item = ready[key]
            request = "agency-" + secrets.token_hex(16)
            pending[key] = dict(request=request, client=args["client"], at=now(),
                                delivery=dict(item, clientRequestId=request, projectId=case["space"]))
        item = pending[key]
        require(item["client"] == args["client"] and "thread" not in item)
        return item["delivery"]

    entry = pending[key]
    required = ("id", "request", "space", "thread", "run")
    extra = {"dispatch": (), "continue-run": ("previous",), "result": ("status", "evidence", "summary")}
    fields(args, *required, *extra[command])
    require(args["space"] == case["space"] and args["request"] == entry["request"])
    thread, run = t3_id(args["thread"]), t3_id(args["run"])
    if command in ("dispatch", "continue-run"):
        if command == "continue-run":
            require(thread == entry["thread"] and entry["run"] == args["previous"])
        if "thread" not in entry or command == "continue-run":
            seen = [*case["attempts"], *pending.values()]
            require(not any(item.get("run") == run and item.get("thread") == thread for item in seen))
            if command == "continue-run":
                case["attempts"].append(dict(id=key, thread=thread, run=entry["run"], at=now(),
                                             request=entry["request"], status="continued"))
            entry.update(thread=thread, run=run)
        require(entry["thread"] == thread and entry["run"] == run)
        return
    require(entry["thread"] == thread and entry["run"] == run)
    require(args["status"] in ("completed", "failed", "cancelled", "interrupted", "rolled_back"))
    record = dict(args, at=now(), summary=line(args["summary"]), evidence=line(args["evidence"]))
    case["attempts"].append(record)
    if args["status"] == "completed":
        case["completed"][key] = record
    else:
        case["failures"][key] = record
    del pending[key]


def queue(root, case):
    pending = [{k: v for k, v in entry.items() if k != "delivery"}
               | {"id": step, "withdraw": state.withdrawal(entry)}
               for step, entry in case["pending"].items()]
    if "automation" in case["plan"]:
        return operations.queue(case, pending)
    try:
        ready = [step["id"] for step in assignments(root, case, "codex")]
    except progress.ERRORS:
        return dict(ready=[], pending=pending, failures=case["failures"], reconcile=True)
    return dict(ready=ready, pending=pending, failures=case["failures"], completed=case["completed"],
                resources=budget.agency(case))


def add_note(data, case, args):
    replaces = args.pop("replaces", None)
    fields(args, "kind", "text", "source")
    require(args["kind"] in ("fact", "decision", "constraint", "lesson"))
    notes = data["notes"]
    key = len(notes) + 1
    if replaces is not None:
        require(type(replaces) is int and 0 < replaces < key)
        old = notes[replaces - 1]
        require(not old.get("replaced_by") and old["kind"] == args["kind"])
        old["replaced_by"] = key
        refs = case.get("plan", {}).get("memory", {})
        if any(replaces in ids for ids in refs.values()):
            if case["stage"] == "approval":
                advance(case, "discovery")
            elif case["stage"] == "ready":
                case.pop("technical")
                advance(case, "build")
            if case["stage"] == "build" and "automation" in case:
                operations.block(case, "verify_inputs")
    notes.append(dict(id=key, at=now(), process=case["process"], kind=args["kind"],
                      text=line(args["text"]), source=line(args["source"])))


def context(data, args):
    require(set(args) <= {"before"})
    end = args.get("before", len(data["notes"]) + 1)
    require(type(end) is int and end > 0)
    current = [n for n in data["notes"] if not n.get("replaced_by") and n["id"] < end]
    return dict(project=data["cases"][-1]["project"], notes=current[-10:],
                before=current[-10]["id"] if len(current) > 10 else None,
                recent=[dict(process=c["process"], stage=c["stage"], updated=c["updated"],
                             effect=c.get("effect", {}).get("status")) for c in data["cases"][-5:]])


def change(root, data, case, command, args):
    if command == "propose":
        propose(data, case, args)
    elif command == "expense":
        agency_board.expense(case, args, label)
    elif command == "assist":
        agency_board.assist(case, args, label)
    elif command == "reconcile":
        fields(args, "request", "evidence")
        with operations.lease(root):
            require("automation" in case["plan"])
            operations.reconcile(case, args["request"], line(args["evidence"]))
    elif command == "check-now":
        fields(args, "id")
        operations.check_now(case, label(args["id"]))
    elif command == "technical":
        technical(root, data, case, args)
    elif command == "operator":
        require(case["stage"] == "pilot")
        fields(args, "evidence")
        case["operator"] = dict(evidence=line(args["evidence"]), at=now())
        advance(case, "measurement")
    elif command == "measure":
        measure(case, args)
    elif command in ("reserve", "dispatch", "continue-run", "result", "resolve", "workflow"):
        return coordinate(root, case, command, args)
    else:
        raise ValueError("Unknown command")


def view(root, data, actor):
    require(data, "Нет активного внедрения")
    case = data["cases"][-1]
    require(case["actor"] == actor, "Другой координатор. Сверь проект и продолжение")
    result = {k: case[k] for k in ("project", "process", "stage", "follow_up", "updated", "effect", "measurements",
                                    "technical", "operator", "plan") if k in case}
    result.update(revision=data["revision"], next_action=state.ACTIONS[case["stage"]],
                  reply=state.reply(case), code=case["code"], authorizes_actions=False)
    result["promises"] = [p for p in data["promises"] if "done" not in p]
    if case["stage"] == "build":
        result.update(queue=queue(root, case))
        if "automation" in case["plan"]:
            result.update(approval=operations.approval(case), automation=operations.status(case))
            if "cause" in case["automation"]:
                result["stopped_by"] = case["automation"]["cause"]
    result["summary"] = agency_context.summary(case, result.get("queue", {}))
    return result


def execute(root, actor, command, revision, args):
    if command == "board":
        return board(root)
    if command in ("status", "context", "recover"):
        data = state.read(root)
        require(data)
        case = data["cases"][-1]
        if command == "recover":
            require(case["stage"] not in ("closed", "cancelled"))
            return dict(reply="продолжи внедрение " + case["code"], authorizes_actions=False)
        if command == "context":
            require(case["actor"] == actor or case["stage"] in ("closed", "cancelled"))
            pending = queue(root, case) if case["stage"] == "build" else {}
            return dict(context(data, args), summary=agency_context.summary(case, pending))
        return view(root, data, actor)
    require(command == "start" or revision is not None, "Перечитай номер версии")
    delivery = None
    replay = False
    with state.edit(root, revision) as data:
        if command == "start":
            start(data, actor, args)
        else:
            case = data["cases"][-1]
            require(case["stage"] != "setup")
            require(case["actor"] == actor and (case["stage"] not in ("closed", "cancelled")
                                                or command in ("settle", "expense")))
            if command == "note":
                add_note(data, case, args)
            elif command in ("follow-up", "promise", "settle"):
                commitments(data, case, command, args)
            else:
                replay = command == "reserve" and args["id"] in case["pending"]
                delivery = change(root, data, case, command, args)
            case["updated"] = now()
    result = view(root, data, actor)
    if delivery:
        result["delivery"] = delivery
        result["reservation"] = "reconcile" if replay else "reserved"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=["start", "status", "propose", "technical", "operator", "measure",
                                           "workflow", "reserve", "dispatch", "continue-run", "result", "resolve",
                                           "note", "context", "recover", "reconcile", "check-now", "expense", "assist",
                                           "follow-up", "promise", "settle", "board"])
    parser.add_argument("--session")
    parser.add_argument("--html", action="store_true")
    parser.add_argument("--revision", type=int)
    parser.add_argument("--data")
    options = parser.parse_args()
    try:
        root = project_root(".")
        actor = options.session
        if os.getenv("CODEX_THREAD_ID"):
            host = progress.session(dict(hook_event_name="UserPromptSubmit",
                                         session_id=os.environ["CODEX_THREAD_ID"]), root)
            require(not actor or actor == host)
            actor = host
        require(options.command == "board" or (actor and progress.DIGEST.fullmatch(actor)))
        payload = options.data
        if payload is None and options.command not in ("status", "context", "recover", "board"):
            payload = sys.stdin.read(65537)
        require(not payload or len(payload) <= 65536)
        args = json.loads(payload or "{}", object_pairs_hook=unique_keys)
        require(isinstance(args, dict))
        require(not options.html or options.command == "board")
        result = execute(root, actor, options.command, options.revision, args)
        print(agency_board.report(result) if options.html else json.dumps(result, ensure_ascii=False))
    except (*progress.ERRORS, IndexError, AttributeError):
        parser.error("Проверь проект, сеанс, этап, версию карточки и данные по agency.md")


if __name__ == "__main__":
    main()
