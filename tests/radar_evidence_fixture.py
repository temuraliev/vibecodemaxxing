"""Successful second-model wire response for unrelated delivery and editor tests."""

import json


PAGE = "В открытой документации приведён пример работы."


def model_review(directory, *args):
    data = json.loads((directory / "evidence.json").read_text())
    checks = [dict(id=row["id"], relation=row.get("status", "confirmed"), quote=PAGE)
              for row in data["entries"] if "source" in row]
    coverage = ([dict(part=1, claims=[row["id"] for row in data["entries"]], missing=[])]
                if data["parts"] else [])
    return json.dumps(dict(checks=checks, coverage=coverage, advice_supported=True))
