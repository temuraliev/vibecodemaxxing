"""Local skill suggestions from explicitly attributed, confirmed mistakes."""

import hashlib
import json
import time
from collections import defaultdict
from pathlib import Path

GAPS = {
    "retry": "Повтори запрос после потери ответа через другой вход. Сверь число записей и результат для другого клиента.",
    "boundary": "Проверь значение на границе и по обе стороны. Сверь результат и сохранённое состояние.",
    "entry": "Пройди одно правило через каждый вход. Сверь решения и побочные эффекты.",
    "root-cause": "Проверь объяснение сбоя на соседнем случае, где меняется только предполагаемая причина.",
    "visual": "Сопоставь экран с выбранным эталоном на двух ширинах и проверь состояние при ошибке.",
    "scope": "Сопоставь весь diff с поручением. Проверь новые файлы и сохранность исходных изменений.",
    "evidence": "Проверь, что доказательство относится к этой версии. Подставь устаревший результат как контроль.",
    "owner-decision": "Покажи владельцу варианты с последствиями до изменения поведения. Проверь границы согласия.",
    "handoff": "Повтори следующий шаг в чистом контексте. Проверь, что результат и оставшийся пробел понятны.",
    "research": "Сопоставь варианты на одном примере и версии. Отдели измеренный эффект от ожиданий.",
}


def attribution(state, args, confirmed, label):
    if args.skill is None and args.gap is None:
        return {}
    if not confirmed or not args.skill or args.gap not in GAPS:
        raise ValueError("Supply --skill and --gap together only for a confirmed problem")
    name = label(args.skill)
    harness = Path(__file__).resolve().parents[1]
    source = (harness / "agents/workflow_architect.md" if name == "workflow-architect"
              else harness / "skills" / name / "SKILL.md")
    if not source.is_file():
        raise ValueError("Unknown harness skill")
    # Bind evidence at write time under the ledger lock. Tasks are grouped by name on read,
    # so traversing the groups cannot tell which task supplied the original observation.
    kind = "release" if args.action == "release" else "task"
    original = examples_by_gap(state)[name, args.gap].get(args.evidence, {})
    if kind in original:
        return {}  # Keep the product event, attribute the omission only once.
    return {"skill": name, "gap": args.gap}


def validate_tags(item, confirmed, require, identifier):
    if "skill" in item or "gap" in item:
        # A skill may have been retired since the observation.
        require(confirmed and identifier(item.get("skill")) and identifier(item.get("issue")))
        require(isinstance(item.get("gap"), str) and item["gap"] in GAPS)


def examples_by_gap(state):
    groups = defaultdict(dict)
    for kind in ("task", "release"):
        for name, row in state.get(kind + "s", {}).items():
            for event in row.get("events", [row]):
                if "skill" in event:
                    group = groups[event["skill"], event["gap"]]
                    # Re-reporting a case cannot increase the sample. Preserve incident status.
                    example = group.setdefault(event["evidence"], {"issue": event["issue"]})
                    if example.setdefault(kind, name) != name:
                        raise ValueError("Invalid quality history. Conflicting skill evidence")
    return groups


def proposal_id(skill, gap, examples):
    # Task timestamps have second precision. Bind the decision to actual evidence instead.
    payload = json.dumps([skill, gap, sorted(examples)]).encode()
    return "skill-" + hashlib.sha256(payload).hexdigest()[:20]


def proposals(state):
    reviews = state.get("skill_reviews", [])
    closed = {r["id"] for r in reviews}
    reviewed = {(r["skill"], r["gap"]): set(r["examples"]) for r in reviews}
    result = []
    for (skill, gap), examples in sorted(examples_by_gap(state).items()):
        tasks = len({v["task"] for v in examples.values() if "task" in v})
        incidents = sum("release" in v for v in examples.values())
        key = proposal_id(skill, gap, examples)
        if key in closed or (tasks < 2 and not incidents):
            continue
        previous = reviewed.get((skill, gap), set())
        example = next(e for e in examples if e not in previous)
        result.append({"id": key, "skill": skill, "gap": gap, "tasks": tasks, "incidents": incidents,
                       "recheck": bool(previous), "example": example, "examples": examples, "suggestion": GAPS[gap],
                       "comparison": "Сравни обе версии на одном примере и на исправном варианте. "
                                     "Согласуй правку с владельцем."})
    return result


def validate_reviews(state, require, identifier, number):
    reviews = state.get("skill_reviews", [])
    require(isinstance(reviews, list))
    groups = examples_by_gap(state)
    seen = set()
    for review in reviews:
        require(isinstance(review, dict))
        fields = {"id", "skill", "gap", "outcome", "at", "evidence", "examples"}
        require(all(identifier(review.get(k)) for k in ("id", "skill", "gap", "evidence")))
        require(number(review.get("at")) and review.get("outcome") in ("applied", "dismissed"))
        skill, gap, cases = review["skill"], review["gap"], review.get("examples")
        require(isinstance(cases, list) and cases and all(identifier(v) for v in cases))
        require(cases == sorted(set(cases)) and set(cases) <= groups[skill, gap].keys())
        require(review["id"] == proposal_id(skill, gap, cases) and review["id"] not in seen)
        seen.add(review["id"])
        if review["outcome"] == "applied":
            fields.update(("owner_approved", "example", "before_run", "after_run"))
            require(review.get("owner_approved") is True and review.get("example") in cases)
            require(all(identifier(review.get(k)) for k in ("before_run", "after_run")))
            require(len({review["before_run"], review["after_run"], review["evidence"]}) == 3)
        require(set(review) == fields)


def resolve(state, args):
    proposal = next((p for p in proposals(state) if p["id"] == args.proposal), None)
    if not proposal:
        raise ValueError("Unknown or outdated proposal. Read the current report")
    entry = {k: proposal[k] for k in ("id", "skill", "gap")}
    entry.update(outcome=args.outcome, evidence=args.evidence, at=time.time_ns(),
                 examples=sorted(proposal["examples"]))
    if args.outcome == "applied":
        if (not args.owner_approved or args.example not in proposal["examples"]
                or not args.before_run or not args.after_run
                or len({args.before_run, args.after_run, args.evidence}) != 3):
            raise ValueError("Supply owner approval, an example and separate before, after and decision IDs")
        entry.update(example=args.example, before_run=args.before_run, after_run=args.after_run,
                     owner_approved=True)
    elif args.example or args.before_run or args.after_run or args.owner_approved:
        raise ValueError("A dismissal needs only the decision reference")
    state["skill_reviews"] = [*state.get("skill_reviews", []), entry]
