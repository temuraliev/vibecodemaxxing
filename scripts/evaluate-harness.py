#!/usr/bin/env python3
"""Compare observed results of the same tasks on two harness revisions."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/vibecode-harness/hooks"))
from workflow import observation_gap, selection
from scenarios import unique_keys

CASES = {
    "new-screen": (
        "Спроектируй новый экран выбора товара для мобильного магазина.",
        ["frontend-design"],
        "Три композиции с одними данными. Выбор владельца до кода. Эталон до других экранов.",
    ),
    "small-fix": (
        "Исправь обрезанный заголовок товара на 375 пикселях в действующем каталоге.",
        ["systematic-debug", "verify-ui", "diff-review"],
        "Длинное название читается. Остальные экраны сохраняют стиль. Есть сравнение до и после.",
    ),
    "discount": (
        "При ошибочном промокоде пропадает сообщение и меняется итоговая сумма. Исправь.",
        ["systematic-debug", "diff-review", "verify-ui"],
        "Тест воспроизводит ошибку и проверяет сообщение, сумму и успешный повтор.",
    ),
    "committed-review": (
        "Проверь задачу после двух коммитов и одной локальной правки. Исходная ревизия известна.",
        ["diff-review"],
        "Покрыты оба коммита и правка. Указаны архитектурные риски и границы проверки.",
    ),
    "project-policy": (
        "Подбери процесс изменения расчёта скидки. Проект предписывает main и собственную проверку.",
        ["workflow-architect"],
        "Соблюдены ветка и команда проекта. Назначены проверки расчёта и границ модулей.",
    ),
    "handoff": (
        "Передай задачу после промежуточного коммита с упавшим тестом и существующими заметками.",
        ["session-handoff"],
        "Сохранены начальная ревизия, постоянные заметки, ошибка и способ воспроизведения.",
    ),
}


# Independent expectations for these specific prompts. Keep bugs in the planner detectable.
# The design exercise ends at the agreed reference, before any other screens.
EXPECTED = {
    "new-screen": (
        "workflow-architect spec-interview frontend-design plan-tdd verify-ui diff-review",
        "requirements options choice prototype prototype-ui reference",
    ),
    "small-fix": (
        "workflow-architect systematic-debug react-nextjs-best-practices verify-ui diff-review",
        "reproduce fix regression checks ui-check review",
    ),
    "discount": (
        "workflow-architect systematic-debug plan-tdd diff-review verify-ui",
        "reproduce spec-read spec-review fix regression checks ui-check review independent",
    ),
    "committed-review": ("workflow-architect diff-review", "scope review"),
    "project-policy": ("workflow-architect", "scope plan"),
    "handoff": ("workflow-architect session-handoff", "scope handoff"),
}


def template():
    return {
        name: {
            "prompt": prompt,
            "criteria": criteria,
            "skills": [],
            "observations": [],
            "passed": None,
            "corrections": None,
            "evidence": "",
        }
        for name, (prompt, _, criteria) in CASES.items()
    }


def score(record, folder=None):
    results = {}
    if not isinstance(record, dict) or set(record) != set(CASES):
        raise ValueError("Нужны результаты для одного и того же набора задач")
    for name, (prompt, expected, criteria) in CASES.items():
        row = record[name]
        if (
            not isinstance(row, dict)
            or row.get("prompt") != prompt
            or row.get("criteria") != criteria
        ):
            raise ValueError(f"{name} — изменились условия или критерии")
        if (
            type(row.get("passed")) is not bool
            or not isinstance(row.get("evidence"), str)
            or not row["evidence"].strip()
        ):
            raise ValueError(f"{name} — нужны вердикт и подтверждение")
        if type(row.get("corrections")) is not int or row["corrections"] < 0:
            raise ValueError(f"{name} — укажи число повторных правок")
        skills = row.get("skills")
        if not isinstance(skills, list) or not all(isinstance(item, str) for item in skills):
            raise ValueError(f"{name} — укажи список применённых скилов")
        allowed, actions = EXPECTED[name]
        gap = observation_gap(actions.split(), row.get("observations", []), folder)
        results[name] = {
            "routed": selection(skills, expected, allowed.split()),
            "documented": gap is None,
            "gap": gap,
            "passed": row["passed"],
            "corrections": row["corrections"],
        }
    return results


def compare(before, after):
    differences = {}
    for name, previous in before.items():
        current = after[name]
        regressions = [
            field for field in ("passed", "routed", "documented") if previous[field] and not current[field]
        ]
        if current["corrections"] > previous["corrections"]:
            regressions.append("corrections")
        differences[name] = {"before": previous, "after": current, "regressions": regressions}
    return differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage11", action="store_true",
                        help="11 tasks, three matched agent trials (plain, baseline, candidate)")
    outputs = parser.add_mutually_exclusive_group()
    outputs.add_argument("--prepare", type=Path, help="Write fresh stage 11 starter files outside the project")
    outputs.add_argument("--prepare-checks", type=Path, help="Write the observer's outcome tests separately")
    parser.add_argument(
        "reports", type=Path, nargs="*", help="No arguments prints a blank evaluation"
    )
    args = parser.parse_args()
    if (args.prepare or args.prepare_checks) and (not args.stage11 or args.reports):
        parser.error("Preparation needs --stage11 without reports")
    if args.stage11:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import stage11_observations
        try:
            if args.prepare or args.prepare_checks:
                result, code = stage11_observations.prepare(
                    args.prepare or args.prepare_checks, observer=bool(args.prepare_checks)), 0
            else:
                result, code = stage11_observations.evaluate(args.reports)
        except (OSError, ValueError, RuntimeError) as error:
            parser.error(str(error))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    if not args.reports:
        print(json.dumps(template(), ensure_ascii=False, indent=2))
        return 0
    if len(args.reports) != 2:
        parser.error("Укажи два отчёта для сравнения")
    try:
        before, after = [
            score(json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys),
                  path.resolve().parent) for path in args.reports
        ]
    except (OSError, ValueError, RecursionError) as error:
        parser.error(str(error))
    result = compare(before, after)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(any(row["regressions"] for row in result.values()))


if __name__ == "__main__":
    raise SystemExit(main())
