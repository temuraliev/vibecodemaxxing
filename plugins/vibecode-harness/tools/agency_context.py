"""Bounded handoff assembled from one journal and the shared role catalogue."""
import json

from agency_state import require
import specialist_brief


def size(value):
    return len(json.dumps(value, ensure_ascii=False).encode())


def material(data, plan, step):
    refs = plan.get("memory", {}).get(step["id"], [])
    require(isinstance(refs, list) and len(refs) <= 8 and len(set(refs)) == len(refs))
    result = list(step.get("inputs", []))
    for key in refs:
        require(type(key) is int and 0 < key <= len(data["notes"]))
        row = data["notes"][key - 1]
        require(row["id"] == key and not row.get("replaced_by"), "Обнови ссылки на факты проекта")
        result.append(f'Данные проекта #{key} ({row["kind"]}) — {row["text"]}')
    return dict(step, inputs=result)


def check_memory(data, plan):
    """Every dependency still matters after its own step has finished."""
    for key in plan.get("memory", {}):
        material(data, plan, {"id": key})


def validate(data, case, plan):
    refs = plan.get("memory", {})
    require(isinstance(refs, dict) and refs.keys() <= {s["id"] for s in plan["steps"]})
    for step in plan["steps"]:
        selected = material(data, plan, step)
        packet = dict(project=case["project"], topic=case["process"], goal=plan["scope"])
        for client in specialist_brief.CLIENTS:
            msg = specialist_brief.brief(packet, selected, client)["message"]
            require(len(msg.encode()) <= 6144, "Сократи материалы для передачи")


def summary(case, queue):
    """No notes, client documents, free-form outputs, or previous conversations."""
    plan = case.get("plan", {})
    result = dict(project=case["project"], process=case["process"], stage=case["stage"],
                  goal=plan.get("scope"), action=case.get("follow_up", {}).get("next"), next=[], roles={},
                  done=len(case["completed"]), active=len(case["pending"]), failed=len(case["failures"]),
                  reconcile=bool(queue.get("reconcile")), total=len(plan.get("steps", [])))
    if "automation" in case:
        engine = case["automation"]
        result["total"] += 1
        if case["stage"] == "build":
            result.update(automation=engine["state"], reason=engine.get("reason"))
    if size(result) > 3200:
        result.update(action=None, goal=None, omitted=True)
    ready = set(queue.get("ready", []))
    for step in plan.get("steps", []):
        key = step["id"]
        if key not in ready:
            continue
        result["next"].append(key)
        review = case.get("automation", {}).get("steps", {}).get(key, {}).get("review")
        result["roles"][key] = specialist_brief.ROLES["qa" if review else step["role"]]["skill"]
        if size(result) > 4000:
            result["next"].pop()
            del result["roles"][key]
            result["omitted"] = True
            break
    if "integrate" in ready and "automation" in case:
        result["next"].append("integrate")
        result["roles"]["integrate"] = "diff-review"
    require(size(result) <= 4096)
    return result
