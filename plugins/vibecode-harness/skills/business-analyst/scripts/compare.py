"""Compare anonymized, aggregate staff time per operation on stdin. No storage."""

from datetime import date
import json
import sys


DIMENSIONS = ("project", "process", "cohort", "method")


def require(ok):
    if not ok:
        raise ValueError


def count(value, minimum=0):
    require(type(value) is int and minimum <= value <= 2**53 - 1)


def window(row):
    require(isinstance(row, dict) and row.keys() == {
        *DIMENSIONS, "source", "start", "end", "cases", "seconds", "errors", "duplicates"
    })
    for name in (*DIMENSIONS, "source"):
        value = row[name]
        require(isinstance(value, str) and value.strip() and value.isprintable())
    start, end = date.fromisoformat(row["start"]), date.fromisoformat(row["end"])
    require(start <= end and start.isoformat() == row["start"] and end.isoformat() == row["end"])
    count(row["cases"], 1)
    for name in ("seconds", "errors", "duplicates"):
        count(row[name])
    require(row["errors"] <= row["cases"])
    return start, end


def metrics(row):
    return dict(cases=row["cases"], seconds_per_case=round(row["seconds"] / row["cases"], 2),
                error_percent=round(100 * row["errors"] / row["cases"], 2), duplicates=row["duplicates"])


def compare(data):
    require(isinstance(data, dict) and data.keys() == {"min_cases", "target_seconds", "before", "after"})
    count(data["min_cases"], 1)
    count(data["target_seconds"])
    periods = {k: window(data[k]) for k in ("before", "after") if data[k] is not None}
    missing = ["missing_" + k for k in ("before", "after") if k not in periods]
    if missing:
        return dict(status="insufficient", issues=missing)
    before, after = data["before"], data["after"]
    n, m = before["cases"], after["cases"]
    first, last = periods["before"]
    start, end = periods["after"]
    issues = ["different_" + k for k in DIMENSIONS if before[k] != after[k]]
    if last >= start or end - start != last - first:
        issues.append("incompatible_periods")
    if min(n, m) < data["min_cases"]:
        issues.append("small_sample")
    if issues:
        return dict(status="insufficient", issues=issues)

    # Compare ratios exactly. Round only for display.
    saved = before["seconds"] * m - after["seconds"] * n
    if saved <= 0:
        issues.append("no_time_gain")
    if after["seconds"] > data["target_seconds"] * m:
        issues.append("above_target")
    if after["errors"] * n > before["errors"] * m:
        issues.append("error_rate_increased")
    if after["duplicates"]:
        issues.append("duplicates")
    return dict(status="target_missed" if issues else "observed_target_met", issues=issues,
                before=metrics(before), after=metrics(after), seconds_saved_per_case=round(saved / (n * m), 2))


def main():
    try:
        result = compare(json.load(sys.stdin))
    except (ValueError, TypeError, RecursionError):
        print("Проверь формат, даты и целые значения по карточке внедрения.", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return int(result["status"] != "observed_target_met")


if __name__ == "__main__":
    sys.exit(main())
