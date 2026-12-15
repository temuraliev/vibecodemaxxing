"""One read-only view of technical readiness. A review is never a release decision."""
import subprocess

import quality
import review_evidence
import workflow
from verification import git, review_scope, scope_review

ACTIONS = {
    "options": "Показать три варианта.",
    "choice": "Дождаться выбора владельца.",
    "spec-read": "Передать независимому QA только черновик. Получить пересказ и пробелы без истории и решений.",
    "spec-review": "Передать тому же QA решения отдельно. Сверить тот же черновик и получить контрпример.",
    "prototype": "Проверить выбранный прототип на телефоне и компьютере.",
    "reference": "Дождаться утверждения эталона.",
    "implement": "Внести согласованные изменения.",
    "checks": "Проверить всю задачу от исходной версии.",
    "checking": "Дождаться полной проверки.",
    "repair": "Исправить ошибки проверок.",
    "review": "Получить ревью текущей версии.",
    "revise": "Разобрать замечания и повторить ревью.",
    "acceptance": "Подтвердить приёмку интерфейса с владельцем.",
    "ready": "Можно завершить техническую задачу.",
    "accepted": "Приёмка записана. Можно завершить задачу.",
    "done": "Задача завершена.",
    "blocked": "Проверить доступность журнала и версию проекта.",
}
ERRORS = (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError)
REGRESSION = "Повторить check с --fix, --regression-test и --failure-evidence."
REVIEW_MESSAGES = {
    "stale": "Ревью относится к другой версии.",
    "blocked": "Нужна доработка. Проверяющий обнаружил блокирующие замечания.",
    "invalid": "Заключение не удовлетворяет требованиям задачи.",
    "conflict": "Другая задача требует дополнительных проверок этой версии.",
    "insufficient-evidence": "Проверяющему не хватило подтверждений.",
    "unavailable": "Журнал проверок недоступен.",
}


def target(row):
    return {k: row["current"][k] for k in ("base", "head", "snapshot")}


def changed(row):
    return (row.get("extension_start") != row["current"]
            and any(row["origin"][k] != row["current"][k] for k in ("head", "snapshot")))


def needs_regression(row):
    # Older open fix cards predate the flag. Never infer a waiver from its absence.
    return row["intent"] == "fix" or bool(row.get("regression_required"))


def requirements(row, state, name=None, policy=None, *, version=None):
    """Both the card and the ledger apply the strongest known requirements."""
    if name is None:
        name = row.get("journal", row["task"])
    policy = policy or {}
    event = state.get("tasks", {}).get(name, {})
    if version is None and row:
        version = target(row)
    required = review_evidence.recorded_requirements(state, name, version)
    high = ("high" in required or policy.get("risk") == "high" or event.get("risk") == "high"
            or bool(row and row["risk"]))
    ui = ("ui" in required or policy.get("ui") or event.get("ui", False)
          or state.get("captures", {}).get(name, {}).get("ui", False)
          or bool(row and (row["intent"] in workflow.UI or row.get("ui_impact"))))
    fix = "fix" in required or event.get("regression_required", False) or bool(row and needs_regression(row))
    return high, ui, fix


def workflow_flags(row, state, *, version=None):
    high, ui, fix = requirements(row, state, version=version)
    return [k for k, needed in (("fix", fix), ("high", high), ("ui", ui)) if needed]


def retain_requirements(row, state, actual=None, *, matching_only=False):
    """Only grow local metadata. Never rewrite a reviewer's decision or observation."""
    name = row.get("journal", row["task"])
    reviews = state.get("reviews", [])
    if not reviews:
        return
    # Another open card can already have reviewed these files before this
    # session's first Stop. Don't claim a tree inherited unchanged at start.
    observed = dict(row, current=actual) if actual else row
    version = target(observed)
    include_version = changed(observed)
    if matching_only and (not include_version or not any(r["target"] == version for r in reviews)):
        return
    flags = workflow_flags(row, state, version=version)
    review_evidence.extend_requirements(state, flags, version=version if include_version else None,
                                        task=None if matching_only else name)


def has_full_check(row, ui, fix=False):
    return (not row.get("checking") and row["checks"] == "passed"
            and row.get("checked_version") == row["current"]
            and (not (fix or needs_regression(row)) or row.get("checked_regression") is True)
            and (not ui or row.get("checked_ui") is True))


def record_checks(row, result, full, manual=False):
    """A filtered Stop run, old checks=passed or an empty run cannot certify a task."""
    status = result["status"]
    if result.get("timed_out"):
        if row["checks"] != "failed":
            row["checks"] = "pending"
    elif status in {"failed", "passed"}:
        row["checks"] = status
    if status == "failed" or full or result.get("timed_out"):
        row.pop("checked_version", None)
        row.pop("checked_ui", None)
        row.pop("manual_result", None)
        row.pop("checked_regression", None)
    if (full and status == "passed" and result.get("checks")
            and all(c["status"] == "passed" for c in result["checks"])):
        row["checked_version"] = row["current"]
        row["checked_ui"] = result.get("review", {}).get("ui") is True
        row["checked_regression"] = result.get("regression", {}).get("status") == "passed"
        if manual and result.get("review"):
            # Retain Stop's public fields, never replay arguments, logs or approvals.
            checks = [dict(c, command="visual.py suite <screenshots>")
                      if "visual.py" in c.get("command", "") else c for c in result["checks"]]
            row["manual_result"] = dict(checks=checks, review=result["review"])


def decision(root, row, state, view, tasks):
    """Only the current receipt for the bound task can supply evidence."""
    from workflow_scope import BindingConflict, check_binding

    name = view["review_task"]
    event = state.get("tasks", {}).get(name, {})
    latest = next((r for r in reversed(state.get("reviews", [])) if r["task"] == name), None)
    scope = review_scope(root, row["origin"]["base"])
    high, ui, fix = requirements(row, state, name, scope_review(root, scope))
    view.update(high=high, independent="pending" if high else "not-required", ui=ui, regression_required=fix)
    if not latest:
        return
    if latest["target"] != target(row):
        view["review_status"] = "stale"
        return
    if latest["verdict"] != "ready":
        view["review_status"] = latest["verdict"]
        return
    try:
        # A concurrent task can claim this same work after the first review.
        check_binding(root, name, row, tasks, state, scope, latest["target"], "status")
    except BindingConflict as conflict:
        view.update(review_status="conflict", conflicting_task=conflict.task)
        return
    try:
        receipt = review_evidence.admit(root, scope, git, state, latest["id"],
                                        task=name, independent=high, ui=ui)
    except ValueError:
        # Returned work, a self-review under high risk or missing captures must stay open.
        view["review_status"] = "invalid"
        return
    ui = ui or receipt["ui_required"]
    approved = (event.get("result") == "accepted" and event.get("review") == receipt["id"]
                and (not ui or event.get("owner_approved") is True))
    view.update(review_status="ready", review_id=receipt["id"], ui=ui, accepted=approved)
    if receipt["reviewer"] != receipt["author"]:
        view["independent"] = "supplied"


def status(root, row, gate, tasks, state=None):
    view = dict(review_task=row.get("journal", row["task"]), full_check=False, high=row["risk"],
                regression_required=needs_regression(row),
                ui=row["intent"] in workflow.UI or bool(row.get("ui_impact")),
                review_status="pending", review_id=None, accepted=False,
                independent="pending" if row["risk"] else "not-required")
    step = gate
    if gate == "implement" and changed(row):
        try:
            decision(root, row, quality.read(root) if state is None else state, view, tasks)
        except ERRORS:
            step = "blocked"
            view.update(review_status="unavailable", independent="pending")
        else:
            view["full_check"] = has_full_check(row, view["ui"], view["regression_required"])
            view["accepted"] &= view["full_check"]
            if row.get("checking"):
                step = "checking"
            elif row["checks"] == "failed":
                step = "repair"
            elif view["review_status"] == "conflict":
                view["full_check"] = False
                step = "blocked"
            elif not view["full_check"]:
                step = "checks"
            elif view["review_status"] == "blocked":
                step = "revise"
            elif view["review_status"] != "ready":
                step = "review"
            elif view["accepted"]:
                step = "accepted"
            else:
                step = "acceptance" if view["ui"] else "ready"
    action = ACTIONS[step]
    if step == "blocked" and view["review_status"] == "conflict":
        action = f"Сверить требования с задачей {view['conflicting_task']} и выполнить недостающие проверки."
    if step == "review" and view["high"]:
        action = "Получить независимое ревью текущей версии."
    if step == "checks" and view["regression_required"]:
        action = REGRESSION
    return dict(view, step=step, next_action=action)


def reflect_requirements(review, high, ui, fix):
    """Keep the machine-readable checklist accurate even if admission is denied."""
    if high:
        review["risk"] = "high"
    if ui:
        review["ui"] = True
        review.setdefault("ui_evidence", "pending")
    required = review.setdefault("required", [])
    for item, applies in (("independent", high), ("verify-ui", ui), ("visual", ui), ("regression", fix)):
        if applies and item not in required:
            required.append(item)


def report(result, view):
    """Align the two host formats, keeping the command result separate from the task."""
    result["workflow"] = view
    review = result.get("review")
    if review is not None:
        reflect_requirements(review, view["high"], view["ui"], view["regression_required"])
        if view["review_id"]:
            review["id"] = view["review_id"]
            review["independent"] = view["independent"]
            for field in ("test_review", "ui_evidence"):
                if field in review:
                    review[field] = "supplied"
        elif view["high"]:
            review["independent"] = "pending"
    verdict = REVIEW_MESSAGES.get(view["review_status"], "")
    if view["review_id"]:
        verdict = ("Независимое ревью" if view["independent"] == "supplied" else "Ревью")
        verdict += " подтверждено (" + view["review_id"] + ")."
    if result.get("source") == "check":
        if not view["full_check"]:
            result.update(status="skipped", reason="Требования к проверке изменились.")
    elif result["status"] == "passed":
        prefix = "Проверки прошли" if view["full_check"] else "Проверки текущего хода прошли"
        result["reason"] = prefix + " (" + result["reason"].removeprefix("Passed ") + ")."
    elif result.get("reason") == "No changes in this turn":
        result["reason"] = "В этом ходу код не менялся."
    # Lead with the unresolved condition, even after a successful command.
    headline = [verdict, view["next_action"]] if view["review_status"] in REVIEW_MESSAGES else [
        view["next_action"], verdict]
    result["reason"] = " ".join(filter(None, headline)) + "\n" + result["reason"] + " " + view["task"]
