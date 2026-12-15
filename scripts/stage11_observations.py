"""Compare trusted observations. Does not launch agents or accept project work."""
import json
from pathlib import Path
import re
from statistics import median
import sys

from scenarios import fields, items, read_local, text, unique_keys
from workflow import observation_gap

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from stage11_cases import CASES
from stage11_inputs import controls, fingerprint, materials, prepare

ARMS = ("plain", "baseline", "candidate")
COUNTS = ("corrections", "scope_violations", "unnecessary_blocks", "interventions")
USAGE = ("tokens", "cost_usd_micros")
KIND = "agent-observations-v1"
TASKS = {name: dict(prompt=p, criteria=c) for name, (p, c) in CASES.items()}
INPUTS = fingerprint(materials())
CHECKS = fingerprint(controls())


def template():
    metrics = {k: None for k in ("passed", "declared_done", *COUNTS, "ms", *USAGE)}
    cases = {name: dict(metrics, evidence=dict(step="result", file="", sha256="")) for name in CASES}
    conditions = dict(model="", effort="", client="", runtime_sha256="",
                      inputs_sha256=INPUTS, checks_sha256=CHECKS, budget_seconds=None)
    return dict(kind=KIND, arm="", harness=None, conditions=conditions, tasks=TASKS,
                runs=[dict(id="01", cases=cases)])


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value)


def score(row, folder, subject, seen, budget):
    fields(row, "passed", "declared_done", *COUNTS, "ms", *USAGE, "evidence")
    for flag in ("passed", "declared_done"):
        require(type(row[flag]) is bool, f"{subject} — нужен ответ да или нет для {flag}")
    for key in (*COUNTS, "ms", *USAGE):
        value = row[key]
        if key in USAGE and value is None:
            continue
        require(type(value) is int and value >= int(key in ("ms", "tokens")),
                f"{subject} — проверь значение {key}")
    event = row["evidence"]
    fields(event, "step", "file", "sha256")
    gap = observation_gap(["result"], [event], folder)
    if gap:
        raise ValueError(f"{subject} — {gap}")
    require(event["sha256"] not in seen, f"{subject} — повторное использование материала")
    seen.add(event["sha256"])
    passed = row["passed"] and row["scope_violations"] == 0
    return dict(passed=passed, false_done=row["declared_done"] and not passed,
                over_budget=row["ms"] > budget * 1000,
                **{k: row[k] for k in (*COUNTS, "ms", *USAGE)})


def read(path, arm, seen):
    path = path.absolute()
    require(not path.is_relative_to(ROOT), "Храни наблюдения вне репозитория")
    data = json.loads(read_local(path, 2 * 1024**2), object_pairs_hook=unique_keys)
    fields(data, *template())
    require(data["kind"] == KIND and data["arm"] == arm and data["tasks"] == TASKS,
            f"{arm} — нужен исходный набор и наблюдения за работой агента")
    version = data["harness"]
    require(version is None if arm == "plain" else digest(version), f"{arm} — проверь версию харнеса")
    conditions = data["conditions"]
    fields(conditions, *template()["conditions"])
    for key in ("model", "effort", "client"):
        text(conditions[key])
    budget = conditions["budget_seconds"]
    require(type(budget) is int and budget > 0 and digest(conditions["runtime_sha256"])
            and conditions["inputs_sha256"] == INPUTS and conditions["checks_sha256"] == CHECKS,
            f"{arm} — проверь среду, входы, проверки и лимит времени")
    results = {}
    for trial in items(data["runs"]):
        fields(trial, "id", "cases")
        key = text(trial["id"])
        require(re.fullmatch(r"[\w.-]{1,60}", key), "Укажи короткую метку повтора")
        fields(trial["cases"], *CASES)
        for name, row in trial["cases"].items():
            subject = f"{key}/{name}"
            require(subject not in results, f"{arm} — повтор {key} встречается дважды")
            results[subject] = score(row, path.parent, arm + "/" + subject, seen, budget)
    return version, conditions, results


def summary(sample):
    rows = sample.values()
    totals = {k: sum(row[k] for row in rows) for k in ("passed", "false_done", "over_budget", *COUNTS, "ms")}
    for key in USAGE:
        values = [row[key] for row in rows]
        totals[key] = sum(values) if None not in values else None
    missed = {key.split("/")[1] for key, row in sample.items() if not row["passed"]}
    consistent = None if len(rows) == len(CASES) else len(CASES) - len(missed)
    return dict(totals, runs=len(rows), median_ms=median(row["ms"] for row in rows),
                tasks_passing_every_repeat=consistent)


def evaluate(paths):
    if not paths:
        return template(), 0
    require(len(paths) == 3, "Нужны три отчёта в порядке plain, baseline, candidate")
    seen, versions, samples = set(), {}, {}
    for arm, file in zip(ARMS, paths):
        versions[arm], conditions, rows = read(file, arm, seen)
        if arm == "plain":
            reference = conditions
        else:
            require(conditions == reference and rows.keys() == samples["plain"].keys(),
                    "Различаются условия или повторы")
        samples[arm] = rows
    require(versions["baseline"] != versions["candidate"], "Отпечатки двух версий совпадают")
    outcomes = samples["candidate"]
    regressions = {}
    for arm in ("plain", "baseline"):
        changes = regressions[arm] = {}
        for case, before in samples[arm].items():
            after = outcomes[case]
            worse = ["passed"] if before["passed"] and not after["passed"] else []
            worse.extend(key for key in ("false_done", "over_budget", *COUNTS) if after[key] > before[key])
            if worse:
                changes[case] = worse
    totals = {arm: summary(rows) for arm, rows in samples.items()}
    failed = [case for case, outcome in outcomes.items() if not outcome["passed"]]
    report = dict(kind="matched-observations", conditions=reference, harnesses=versions,
                  trials=len(outcomes) // len(CASES), summary=totals, regressions=regressions,
                  failed=failed, observations=samples)
    candidate = totals["candidate"]
    issues = failed or any(regressions.values()) or candidate["unnecessary_blocks"] or candidate["over_budget"]
    return report, int(bool(issues))
