"""Read local observations for one business location. No scraping, attribution or publishing."""

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ANSWER_COLUMNS = "location,date,engine,mode,point,prompt,lang,run,result,citation,accuracy"
ACTIVITY_COLUMNS = "location,date,channel,segment,metric,count,event"
SIGNALS = {"views", "impressions", "clicks", "directions", "call_clicks", "site_clicks"}
OUTCOMES = {"answered_call", "lead", "booking", "visit", "sale"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique_object(items):
    result = dict(items)
    require(len(items) == len(result), "Повтор ключа в JSON")
    return result


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)


def text(value):
    return isinstance(value, str) and value.strip() == value and bool(value)


def keys(obj, names):
    require(isinstance(obj, dict) and obj.keys() == set(names.split()), "Ожидаются поля " + names)


def day(value):
    require(text(value) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value), "Ожидается дата YYYY-MM-DD")
    return date.fromisoformat(value)


def index_by(records, key, *, empty=False):
    require(isinstance(records, list) and (empty or records), "Ожидается список записей " + key)
    result = {}
    for item in records:
        require(isinstance(item, dict) and text(item.get(key)) and item[key] not in result,
                "Пропуск или повтор " + key)
        result[item[key]] = item
    return result


def validate(data):
    keys(data, "location name area goal languages channels fields observations prompts")
    for key in ("location", "name", "area", "goal"):
        require(text(data[key]), "Заполните " + key)
    for key in ("languages", "channels", "fields"):
        items = data[key]
        require(isinstance(items, list) and items and all(map(text, items)) and len(items) == len(set(items)),
                "Нужны уникальные значения " + key)
    for channel, item in index_by(data["observations"], "channel", empty=True).items():
        keys(item, "location channel date source facts")
        require(item["location"] == data["location"] and channel in data["channels"],
                "Чужая точка или канал в наблюдениях")
        day(item["date"])
        require(text(item["source"]), "Нужен источник наблюдения")
        facts = item["facts"]
        require(isinstance(facts, dict) and facts and facts.keys() <= set(data["fields"])
                and all(map(text, facts.values())), "Проверьте факты. Неизвестные значения пропустите")
    prompts = index_by(data["prompts"], "id", empty=True)
    for question in prompts.values():
        keys(question, "id kind text")
        require(question["kind"] in ("discovery", "brand"), "Нужны discovery или brand")
        versions = question["text"]
        require(isinstance(versions, dict) and versions.keys() == set(data["languages"])
                and all(map(text, versions.values())), "Проверьте языки вопроса")
    return prompts


def compare_facts(data):
    observations = index_by(data["observations"], "channel", empty=True)
    facts = {}
    for field in data["fields"]:
        values = {k: v["facts"][field] for k, v in observations.items() if field in v["facts"]}
        normalized = {" ".join(v.casefold().split()) for v in values.values()}
        if field == "phone":
            normalized = {re.sub(r"[\s().-]", "", v) for v in normalized}
            require(all(re.fullmatch(r"\+?[0-9]+", v) for v in normalized), "Проверьте формат телефона")
        missing = [k for k in data["channels"] if k not in values]
        if not values:
            status = "missing"
        elif len(normalized) > 1:
            status = "conflict"
        elif missing or len(values) < 2:
            status = "partial"
        else:
            status = "consistent"
        facts[field] = dict(status=status, values=values, missing=missing)
    return facts, [key for key in data["channels"] if key not in observations]


def read_csv(path, columns, location, blank=("event",)):
    if not path:
        return
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        require(reader.fieldnames == columns.split(","), "Нужен заголовок " + columns)
        for row in reader:
            valid = row.keys() == set(reader.fieldnames) and all(text(v) or (k in blank and v == "")
                                                               for k, v in row.items())
            require(valid and row["location"] == location, f"CSV, строка {reader.line_num}. Чужая точка или поля")
            day(row["date"])
            yield row


def geo_summary(rows):
    counts = Counter()
    for row in rows:
        result, citation, accuracy = row["result"], row["citation"], row["accuracy"]
        require(result in ("error", "no-answer", "absent", "mention", "recommend")
                and citation in ("own", "external", "both", "none", "unknown")
                and accuracy in ("correct", "wrong", "unknown"), "Проверьте разметку ответа")
        mentioned = result in ("mention", "recommend")
        require(mentioned or accuracy == "unknown", "Без упоминания точность фактов неизвестна")
        if result in ("error", "no-answer"):
            require(citation in ("none", "unknown"), "Нужен ответ для учёта ссылки")
            counts["errors" if result == "error" else "no_answer"] += 1
            continue
        counts["answers"] += 1
        counts["mentions"] += mentioned
        counts["recommendations"] += result == "recommend"
        counts["correct_recommendations"] += result == "recommend" and accuracy == "correct"
        counts["wrong_recommendations"] += result == "recommend" and accuracy == "wrong"
        counts["unchecked_recommendations"] += result == "recommend" and accuracy == "unknown"
        counts["own_links"] += citation in ("own", "both")
        counts["external_links"] += citation in ("external", "both")
        counts["unknown_links"] += citation == "unknown"
        counts["wrong"] += accuracy == "wrong"
        counts["unchecked"] += mentioned and accuracy == "unknown"
    fields = ("answers", "errors", "no_answer", "mentions", "recommendations", "own_links",
              "external_links", "unknown_links", "wrong", "unchecked", "correct_recommendations",
              "wrong_recommendations", "unchecked_recommendations")
    return {k: counts[k] for k in fields}


def geo_counts(rows, prompts):
    # Results are human-coded observations. One evidence ID can support only one run.
    dimensions = ("date", "engine", "mode", "point", "prompt", "lang")
    groups = defaultdict(list)
    runs = set()
    for row in rows:
        prompt = prompts.get(row["prompt"])
        require(prompt and row["lang"] in prompt["text"], "Неизвестный вопрос или язык")
        require(row["run"] not in runs, "Повтор GEO-наблюдения")
        runs.add(row["run"])
        groups[tuple(row[k] for k in dimensions)].append(row)
    output = []
    for group, samples in sorted(groups.items()):
        meta = dict(zip(dimensions, group))
        output.append(dict(meta, kind=prompts[meta["prompt"]]["kind"], **geo_summary(samples)))
    return output


def study_slots(plan, data):
    geo = plan.get("surface") == "geo" if isinstance(plan, dict) else False
    keys(plan, "location engine mode point dates repeats surface" + ("" if geo else " top"))
    require(plan["location"] == data["location"] and data["prompts"], "Нужны вопросы для этой точки")
    require(plan["surface"] in ("geo", "maps", "local-pack", "organic")
            and all(text(plan[k]) for k in ("engine", "mode", "point")), "Укажите площадку, режим и место")
    dates, repeats = plan["dates"], plan["repeats"]
    require(isinstance(dates, list) and len(dates) == 2 and day(dates[0]) < day(dates[1]),
            "Нужны две даты по возрастанию")
    require(type(repeats) is int and (2 if geo else 1) <= repeats <= 1000, "Проверьте число повторов")
    if not geo:
        require(type(plan["top"]) is int and plan["top"] > 0, "Укажите глубину проверки")
    # Bind even the remaining rows of a partially lost sheet to the whole original design.
    frozen = json.dumps([plan, data["prompts"]], sort_keys=True, ensure_ascii=False).encode()
    version = "v1-" + hashlib.sha256(frozen).hexdigest()
    context = {k: plan[k] for k in ("location", "surface", "engine", "mode", "point")}
    slots = {}
    for question in data["prompts"]:
        for lang, sentence in question["text"].items():
            for date_key in dates:
                for index in range(1, repeats + 1):
                    slot = dict(context, version=version, date=date_key, prompt=question["id"],
                                kind=question["kind"], lang=lang, attempt=str(index), question=sentence)
                    slots[date_key, question["id"], lang, str(index)] = slot
    return slots, (["run", "result", "citation", "accuracy"] if geo else ["run", "result", "rank"])


def export_table(columns, rows):
    # Reject the entire export rather than silently rewriting a measured question.
    require(not any(value.startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
                    for row in rows for value in row.values()),
            "Начало поля похоже на формулу. Проверьте столбцы до экспорта CSV")
    writer = csv.DictWriter(sys.stdout, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)


def read_samples(path, slots, labels, location):
    groups = defaultdict(list)
    columns = list(next(iter(slots.values()))) + labels
    seen, runs = set(), set()
    for row in read_csv(path, ",".join(columns), location, labels):
        key = row["date"], row["prompt"], row["lang"], row["attempt"]
        require(key in slots and key not in seen, "Чужая или повторная попытка")
        seen.add(key)
        require(all(row[k] == v for k, v in slots[key].items()), "Изменились условия или вопросы замера")
        if not any(row[k] for k in labels):
            continue
        require(row["run"] and row["run"] not in runs, "Нужен уникальный ID материала")
        runs.add(row["run"])
        groups[key[:3]].append(row)
    return groups


def positions(rows, top):
    counts = dict(in_top=0, absent=0, errors=0)
    for row in rows:
        result, rank = row["result"], row["rank"]
        if result == "found":
            require(re.fullmatch(r"[1-9][0-9]*", rank) and int(rank) <= top, "Позиция вне окна проверки")
            counts["in_top"] += 1
        else:
            require(result in ("absent", "error") and not rank, "Проверьте статус выдачи и позицию")
            counts["errors" if result == "error" else "absent"] += 1
    return counts


def study_report(plan, data, slots, labels, samples):
    observations = read_samples(samples, slots, labels, data["location"])
    geo = plan["surface"] == "geo"
    metric = "correct_recommendations" if geo else "in_top"
    groups = []
    for prompt in data["prompts"]:
        for lang in prompt["text"]:
            pair = []
            for when in plan["dates"]:
                rows = observations[when, prompt["id"], lang]
                counts = geo_summary(rows) if geo else positions(rows, plan["top"])
                missing = plan["repeats"] - len(rows)
                review = sorted(row["run"] for row in rows
                                if row["result"] in ("mention", "recommend") and row["accuracy"] != "correct")
                pair.append(dict(date=when, missing=missing, review_runs=review, **counts))
            if any(r["missing"] or r["errors"] or r.get("no_answer") for r in pair):
                status = "incomplete"
            elif any(r["review_runs"] for r in pair):
                status = "review"
            else:
                status = "complete"
            delta = pair[1][metric] - pair[0][metric] if status == "complete" else None
            groups.append(dict(prompt=prompt["id"], kind=prompt["kind"], lang=lang, status=status,
                               before=pair[0], after=pair[1], delta=delta))
    states = {g["status"] for g in groups}
    overall = next(s for s in ("incomplete", "review", "complete") if s in states)
    return dict(plan=plan, version=next(iter(slots.values()))["version"], metric=metric,
                status=overall, groups=groups)


def windows(compare):
    if not compare:
        return None
    first, second = map(day, compare[:2])
    length = int(compare[2])
    require(0 < length <= (second - first).days and first.weekday() == second.weekday()
            and second.toordinal() + length - 1 <= date.max.toordinal(),
            "Нужны непересекающиеся периоды с началом в один день недели")
    return first, second, length


def activity_counts(rows, periods):
    # A missing day is not an observed zero. Events are anonymous final outcomes.
    groups = defaultdict(Counter)
    events = {}
    for row in rows:
        channel, segment, metric = row["channel"], row["segment"], row["metric"]
        require(segment in ("organic", "paid", "mixed", "unknown"), "Неизвестный сегмент")
        require(metric in SIGNALS | OUTCOMES and re.fullmatch(r"[0-9]+", row["count"]),
                "Неизвестный показатель или значение")
        n, event = int(row["count"]), row["event"]
        when = day(row["date"]).toordinal()
        series = groups[channel, segment, metric]
        if metric in OUTCOMES and n:
            require(event and n == 1, "Нужна одна запись с обезличенным ID на подтверждённое событие")
            identity = metric, event
            if identity in events:
                require(events[identity] == row, "Противоречие для одного события")
                continue
            events[identity] = row
            require(when not in series or series[when] > 0, "Событие противоречит нулю за день")
        else:
            require(not event and when not in series, "Повтор итога дня или лишний ID события")
        series[when] += n

    result = []
    for (channel, segment, metric), series in sorted(groups.items()):
        record = dict(channel=channel, segment=segment, metric=metric, total=sum(series.values()),
                      days=len(series))
        if periods:
            first, second, length = periods
            for key, start in (("before", first), ("after", second)):
                begin = start.toordinal()
                values = [value for d, value in series.items() if begin <= d < begin + length]
                record[key] = sum(values) if len(values) == length else None
            before, after = record["before"], record["after"]
            record["delta"] = after - before if before is not None and after is not None else None
        result.append(record)
    return result


def snapshot_report(path, location, scope):
    snapshot = load_json(path)
    if scope == "site":
        from search_pages import review_pages as review
        keys(snapshot, "location date targets expected pages")
    else:
        from search_backlinks import review_backlinks as review
        keys(snapshot, "location date hosts targets sources")
    require(snapshot["location"] == location, "Снимок другого проекта")
    day(snapshot["date"])
    return review(snapshot)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("profile", type=Path)
    parser.add_argument("--panel", action="store_true", help="Print questions as CSV")
    parser.add_argument("--answers", type=Path)
    parser.add_argument("--activity", type=Path)
    parser.add_argument("--compare", nargs=3, metavar=("BEFORE", "AFTER", "DAYS"))
    parser.add_argument("--site", type=Path, help="Local snapshots of intended public landing pages")
    parser.add_argument("--backlinks", type=Path, help="Reported inbound links and referring page snapshots")
    parser.add_argument("--study", type=Path, help="One paired measurement plan")
    measurements = parser.add_mutually_exclusive_group()
    measurements.add_argument("--sheet", action="store_true", help="Export the planned attempts as CSV")
    measurements.add_argument("--samples", type=Path, help="Completed or partial measurement sheet")
    parser.add_argument("--check", action="store_true", help="Exit 1 for a blocked or incomplete check")
    args = parser.parse_args()
    try:
        data = load_json(args.profile)
        prompts = validate(data)
        facts, missing = compare_facts(data)
        require(not args.check or not (args.panel or args.sheet or args.answers or args.activity),
                "--check применим к профилю, --site, --backlinks или --samples")
        require(not (args.backlinks and (args.sheet or args.panel)), "Ссылки проверяются отдельно от экспорта CSV")
        require(bool(args.study) == bool(args.sheet or args.samples), "Для --study нужны --sheet или --samples")
        require(not (args.study and args.answers), "Отдельно проверьте ответы вне плана")
        if args.study:
            plan = load_json(args.study)
            slots, labels = study_slots(plan, data)
            if args.sheet:
                require(not (args.panel or args.site or args.activity or args.compare), "--sheet выводит только план")
                return export_table(list(next(iter(slots.values()))) + labels, slots.values())
        if args.panel:
            require(not (args.answers or args.activity or args.compare or args.site or args.study),
                    "--panel выводит только вопросы")
            rows = [dict(location=data["location"], prompt=key, kind=prompt["kind"], lang=lang, text=sentence)
                    for key, prompt in prompts.items() for lang, sentence in prompt["text"].items()]
            return export_table(["location", "prompt", "kind", "lang", "text"], rows)
        require(not args.compare or args.activity, "--compare требует --activity")
        location = data["location"]
        geo = geo_counts(read_csv(args.answers, ANSWER_COLUMNS, location), prompts)
        activity = activity_counts(read_csv(args.activity, ACTIVITY_COLUMNS, location), windows(args.compare))
        report = dict(location=location, name=data["name"], goal=data["goal"], facts=facts,
                      sources={o["channel"]: dict(date=o["date"], source=o["source"]) for o in data["observations"]},
                      missing_channels=missing, geo=geo, activity=activity, compare=args.compare,
                      visibility="observed" if any(g["answers"] for g in geo) else "unmeasured",
                      business="observed" if any(r["metric"] in OUTCOMES for r in activity) else "unmeasured")
        if args.samples:
            study = study_report(plan, data, slots, labels, args.samples)
            report["study"] = study
            if any(g[period].get("answers") for g in study["groups"] for period in ("before", "after")):
                report["visibility"] = "observed"
        for scope in ("site", "backlinks"):
            path = getattr(args, scope)
            if path:
                report[scope] = snapshot_report(path, location, scope)
        if args.check:
            checks = {k: report[k]["status"] for k in ("study", "site", "backlinks") if k in report}
            if not checks:
                statuses = {f["status"] for f in facts.values()}
                checks["facts"] = ("conflict" if "conflict" in statuses else
                                   "consistent" if statuses == {"consistent"} else "incomplete")
            report["checks"] = checks
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if args.check and any(state not in ("clear", "complete", "consistent") for state in checks.values()):
            return 1
    except (OSError, ValueError, csv.Error, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    # -I excludes both the working directory and sibling modules. Trust only the installed tools here.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())
