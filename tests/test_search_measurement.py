"""Reproducible SEO/GEO observations, with no external model or account access."""

import csv
import importlib.util
import io
import itertools
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/vibecode-harness"
AUDIT = PLUGIN / "tools/search_audit.py"
ASSETS = PLUGIN / "skills/search-specialist/assets"
PILOTS = ROOT / "docs/search-pilot"

LABELS = {
    "good": ("recommend", "correct"),
    "wrong": ("recommend", "wrong"),
    "unsure": ("recommend", "unknown"),
    "name": ("mention", "correct"),
    "source": ("absent", "unknown"),
    "empty": ("no-answer", "unknown"),
    "failed": ("error", "unknown"),
}


def check(module, steps):
    """Only a correct recommendation qualifies, even when every observation has a source."""
    rows = []
    for i, label in enumerate(steps):
        result, accuracy = LABELS[label]
        rows.append(dict(date="2026-09-10", engine="sample", mode="web", point="p1",
                         prompt="p", lang="uz", run=str(i), result=result, accuracy=accuracy,
                         citation="none" if label in ("failed", "empty") else "external"))
    groups = module.geo_counts(rows, {"p": {"text": {"uz": "Toshkent?"}, "kind": "discovery"}})
    if not steps:
        return groups == []
    group, = groups
    return (group.get("correct_recommendations") == steps.count("good")
            and group["recommendations"] == sum(steps.count(k) for k in ("good", "wrong", "unsure"))
            and group["answers"] == len(steps) - steps.count("failed") - steps.count("empty"))


class Accuracy(unittest.TestCase):
    longMessage = False

    def test_correct_recommendations(self):
        spec = importlib.util.spec_from_file_location("search_audit", AUDIT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for size in range(4):
            for history in itertools.product(LABELS, repeat=size):
                self.assertTrue(check(module, history), f"correct-recommendations {history}")


class Measurement(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.profile = json.loads((ASSETS / "location.json").read_text())
        self.plan = dict(location="example-books", surface="geo", engine="sample", mode="web",
                         point="town-center", dates=["2026-09-10", "2026-10-08"], repeats=2)

    def cli(self, rows=None, *flags, code=0):
        for name, value in (("profile", self.profile), ("plan", self.plan)):
            (self.folder / (name + ".json")).write_text(json.dumps(value))
        args = [sys.executable, "-IB", str(AUDIT), "profile.json", "--study", "plan.json", *flags]
        if rows is None:
            args.append("--sheet")
        else:
            args.extend(["--samples", "observations.csv"])
            with (self.folder / "observations.csv").open("w", newline="", encoding="utf-8-sig") as file:
                writer = csv.DictWriter(file, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
        result = subprocess.run(args, cwd=self.folder, capture_output=True, text=True, timeout=8)
        self.assertEqual(result.returncode, code, result.stderr)
        if code == 2:
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual("", result.stdout)
            return
        if rows is None:
            return list(csv.DictReader(io.StringIO(result.stdout)))
        return json.loads(result.stdout)

    def fill(self):
        rows = self.cli()
        for i, row in enumerate(rows):
            row.update(run=f"receipt-{i}", result="absent")
            if self.plan["surface"] == "geo":
                row.update(citation="none", accuracy="unknown")
        return rows

    def test_matched_comparison_and_wrong_answer(self):
        rows = self.fill()
        self.assertEqual(len(rows), 8)
        after = [r for r in rows if r["prompt"] == "near" and r["date"] == "2026-10-08"]
        after[0].update(result="recommend", citation="external", accuracy="correct")
        after[1].update(result="mention", citation="own", accuracy="correct")
        report = self.cli(list(reversed(rows)), "--check")
        self.assertEqual(report["business"], "unmeasured")
        self.assertEqual(report["visibility"], "observed")
        study = report["study"]
        self.assertEqual(study["status"], "complete")
        self.assertEqual({group["kind"]: group["delta"] for group in study["groups"]},
                         {"discovery": 1, "brand": 0})
        after[1].update(result="recommend", accuracy="wrong")
        study = self.cli(rows, "--check", code=1)["study"]
        group = next(group for group in study["groups"] if group["prompt"] == "near")
        self.assertEqual(group["status"], "review")
        self.assertIsNone(group["delta"])
        self.assertEqual([group["after"][k] for k in ("recommendations", "correct_recommendations",
                                                      "wrong_recommendations")], [2, 1, 1])
        self.assertEqual(group["after"]["review_runs"], [after[1]["run"]])

    def test_blank_or_missing_slot_error_no_answer_and_unchecked(self):
        raw = self.cli()
        report = self.cli(raw, "--check", code=1)
        self.assertEqual(report["visibility"], "unmeasured")
        self.assertTrue(all(g["before"]["missing"] == 2 for g in report["study"]["groups"]))
        rows = self.fill()
        group = self.cli(rows[1:])["study"]["groups"][0]
        self.assertEqual(group["before"]["missing"], 1)
        self.assertIsNone(group["delta"])
        for value, key in (("error", "errors"), ("no-answer", "no_answer"),
                           ("recommend", "unchecked_recommendations")):
            rows[0]["result"] = value
            group = self.cli(rows, "--check", code=1)["study"]["groups"][0]
            self.assertEqual(group["before"][key], 1)
            self.assertIsNone(group["delta"])
        rows[0]["run"] = ""
        self.cli(rows, code=2)

    def test_stale_panel_duplicates_and_mixed_surfaces(self):
        rows = self.fill()
        clash = dict(rows[1], run=rows[0]["run"])
        for bad in (rows + [rows[0]], [rows[0], clash], [dict(rows[0], point="elsewhere")],
                    [dict(rows[0], question="other")], [dict(rows[0], attempt="0")],
                    [dict(rows[0], result="mention", citation="")]):
            self.cli(bad, code=2)
        for key, new in (("location", "other"), ("mode", "api"), ("engine", "other"),
                         ("repeats", 4), ("repeats", 1), ("dates", ["2026-09-10"] * 2)):
            value, self.plan[key] = self.plan[key], new
            self.cli(rows, code=2)
            self.plan[key] = value
        self.profile["prompts"][0]["text"]["en"] += " (edited)"
        self.cli(rows[2:], code=2)

    def test_known_search_depth_and_incompatible_observations(self):
        for surface in ("maps", "local-pack", "organic"):
            self.plan.update(surface=surface, repeats=1, top=5)
            rows = self.fill()
            after = next(r for r in rows if r["date"] == "2026-10-08" and r["prompt"] == "near")
            after.update(result="found", rank="5")
            report = self.cli(rows, "--check")
            self.assertEqual(report["visibility"], "unmeasured")  # no AI observations
            self.assertEqual(report["study"]["metric"], "in_top")
            group = report["study"]["groups"][0]
            self.assertEqual((group["after"]["in_top"], group["delta"]), (1, 1))
            for bad in (dict(after, rank="6"), dict(after, rank="0"), dict(after, result="ad"),
                        dict(after, result="absent"), dict(after, rank="")):
                self.cli([bad], code=2)
            after.update(result="error", rank="")
            self.assertIsNone(self.cli(rows, "--check", code=1)["study"]["groups"][0]["delta"])
            self.plan["top"] = 10
            self.cli(rows, code=2)

    def test_explicit_scope_and_pilot_replay(self):
        self.plan = json.loads((ASSETS / "study.json").read_text())
        self.assertEqual(self.cli(self.fill(), "--check")["study"]["status"], "complete")
        self.cli(None, "--check", code=2)
        self.cli(None, "--panel", code=2)
        for path in sorted(PILOTS.glob("*.json")):
            self.profile = json.loads(path.read_text())
            self.plan["location"] = self.profile["location"]
            rows = self.cli()
            self.assertEqual(len(rows), 8 * self.plan["repeats"] * 2)
            result = self.cli(rows)
            self.assertEqual((result["business"], result["visibility"]), ("unmeasured", "unmeasured"))
            self.assertEqual(len(result["study"]["groups"]), 8)
            self.assertTrue(all(g["delta"] is None for g in result["study"]["groups"]))

    def test_spreadsheet_formula_is_not_exported_as_a_question(self):
        self.profile["prompts"][0]["text"]["en"] = "=1+2"
        self.cli(code=2)
        p = self.folder / "profile.json"
        result = subprocess.run([sys.executable, "-IB", str(AUDIT), str(p), "--panel"],
                                capture_output=True, text=True, timeout=8)
        self.assertEqual((result.returncode, result.stdout), (2, ""))

    def test_full_path_readiness_is_separate_from_customer_outcomes(self):
        site = json.loads((ASSETS / "site.json").read_text())
        site["pages"][0]["x_robots_tag"] = ["noindex"]
        (self.folder / "site.json").write_text(json.dumps(site))
        rows = self.fill()
        answer = self.cli(rows, "--site", "site.json", "--check", code=1)
        self.assertEqual(answer["checks"], {"site": "blocked", "study": "complete"})
        self.assertEqual(answer["business"], "unmeasured")
        (self.folder / "activity.csv").write_text(
            "location,date,channel,segment,metric,count,event\n"
            "example-books,2026-09-10,site,unknown,site_clicks,12,\n"
            "example-books,2026-09-10,unknown,unknown,visit,1,v1\n")
        report = self.cli(rows, "--site", "site.json", "--activity", "activity.csv")
        self.assertEqual(report["business"], "observed")
        self.assertEqual([(r["channel"], r["metric"], r["total"]) for r in report["activity"]],
                         [("site", "site_clicks", 12), ("unknown", "visit", 1)])


class CatalogAcceptance(unittest.TestCase):
    def test_two_entrypoints_same_facts_no_automatic_acceptance(self):
        codex = ROOT / ".agents/skills/vibecode-harness/search-specialist"
        plugin = PLUGIN / "skills/search-specialist"
        for source in (codex, plugin):
            script = source.resolve().parents[1] / "tools/search_audit.py"
            for name in ("gonzo-motors", "gonzo-gaming", "bufet-17"):
                result = subprocess.run([sys.executable, "-IB", str(script), str(PILOTS / (name + ".json")),
                                         "--check"], capture_output=True, text=True, timeout=8)
                self.assertEqual(result.returncode, 1, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["checks"], {"facts": "conflict" if name == "gonzo-motors" else "incomplete"})
        demo = json.loads((ASSETS / "location.json").read_text())
        demo["fields"] = ["address", "hours"]
        demo["observations"].append(dict(demo["observations"][0], channel="site", source="sample-2"))
        with tempfile.TemporaryDirectory() as work:
            f = Path(work) / "location.json"
            f.write_text(json.dumps(demo))
            result = subprocess.run([sys.executable, "-IB", str(AUDIT), str(f), "--check"],
                                    cwd=work, capture_output=True, text=True, timeout=8)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["checks"], {"facts": "consistent"})
