"""One location per audit, using anonymous inputs only. No live search or platform calls."""

import csv
import importlib.util
import itertools
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/vibecode-harness"
CATALOG = ROOT / ".agents/skills/vibecode-harness"
AUDIT = PLUGIN / "tools/search_audit.py"
PILOTS = ROOT / "docs/search-pilot"
ANSWERS = "location,date,engine,mode,point,prompt,lang,run,result,citation,accuracy\n"
ACTIVITY = "location,date,channel,segment,metric,count,event\n"


def observation(channel, phone):
    return dict(location="bookstore-1", channel=channel, date="2026-09-10",
                source="sample-" + channel, facts={"phone": phone, "address": "Park 12"})


def profile():
    return dict(location="bookstore-1", name="La Luna", area="Lima", goal="visits",
                languages=["es", "en"], channels=["local", "site"], fields=["address", "phone"],
                observations=[observation("local", "+51 (1) 123-4567"), observation("site", "+5111234567")],
                prompts=[dict(id="near", kind="discovery", text={"es": "¿Librería?", "en": "Books nearby?"}),
                         dict(id="who", kind="brand", text={"es": "¿La Luna?", "en": "La Luna?"})])


def check(module, steps):
    """Compare every import order to the set of unique booking receipts."""
    rows = [dict(date="2026-09-01", channel="local", segment="mixed",
                 metric="booking", count="1", event=key) for key in steps]
    series = module.activity_counts(rows, None)
    return sum(row["total"] for row in series) == len(set(steps))


class EventHistories(unittest.TestCase):
    longMessage = False

    def test_booking_replay(self):
        spec = importlib.util.spec_from_file_location("search_audit", AUDIT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for size in range(5):
            for history in itertools.product(("a", "b", "c"), repeat=size):
                self.assertTrue(check(module, history), f"unique-booking {history}")


class SearchAudit(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.data = profile()

    def run_audit(self, *args, answers=None, activity=None, invalid=False, panel=False):
        path = self.work / "one.json"
        path.write_text(json.dumps(self.data), encoding="utf-8")
        command = [sys.executable, "-IB", str(AUDIT), str(path), *args]
        for name, rows in (("answers", answers), ("activity", activity)):
            if rows is not None:
                file = self.work / (name + ".csv")
                file.write_text(rows, encoding="utf-8-sig")
                command.extend(["--" + name, str(file)])
        run = subprocess.run(command, cwd=self.work, capture_output=True, text=True, timeout=8)
        self.assertEqual(run.returncode, 2 if invalid else 0, run.stderr)
        if invalid:
            self.assertNotIn("Traceback", run.stderr)
            self.assertFalse(run.stdout)
            return run.stderr
        return list(csv.DictReader(run.stdout.splitlines())) if panel else json.loads(run.stdout)

    def test_conflict_requires_human_and_partial_is_not_verified(self):
        result = self.run_audit()
        self.assertEqual(result["facts"]["phone"]["status"], "consistent")
        self.assertEqual(result["visibility"], "unmeasured")
        self.assertEqual(result["business"], "unmeasured")
        self.data["observations"][1]["facts"]["phone"] = "+5119999999"
        self.assertEqual(self.run_audit()["facts"]["phone"]["status"], "conflict", "phone-conflict")
        self.data["observations"].pop()
        report = self.run_audit()
        self.assertEqual(report["missing_channels"], ["site"])
        self.assertEqual(report["facts"]["phone"]["status"], "partial")
        self.data["observations"].clear()
        self.assertEqual(self.run_audit()["facts"]["phone"]["status"], "missing")

    def test_isolation_and_invalid_data(self):
        self.data["observations"][0]["location"] = "cafe-same-building"
        self.run_audit(invalid=True)
        self.data = profile()
        self.run_audit(activity=ACTIVITY + "cafe,2026-09-01,site,paid,views,3,\n", invalid=True)
        self.run_audit(answers=ANSWERS + "cafe,2026-09-01,test,web,x,near,en,r,absent,none,unknown\n", invalid=True)
        for key, value in (("source", ""), ("date", "2026-11-31"), ("channel", "site")):
            self.data = profile()
            self.data["observations"][0][key] = value
            self.run_audit(invalid=True)
        self.data = profile()
        self.data["prompts"][0]["text"].pop("en")
        self.run_audit(invalid=True)

    def test_repeated_answers_separate_language_prompt_surface_and_errors(self):
        row = "bookstore-1,2026-09-01,engine,web,center,near,en,"
        rows = (ANSWERS + row + "e1,recommend,external,wrong\n"
                + row + "e2,mention,own,correct\n" + row + "e3,absent,none,unknown\n"
                + row + "e4,error,unknown,unknown\n" + row + "e5,no-answer,none,unknown\n"
                + row.replace(",en,", ",es,") + "e6,recommend,none,unknown\n"
                + row.replace(",web,", ",api,") + "e7,absent,none,unknown\n"
                + row.replace(",near,", ",who,") + "e8,mention,both,correct\n")
        report = self.run_audit(answers=rows)
        groups = report["geo"]
        self.assertEqual(len(groups), 4)
        group = next(g for g in groups if g["lang"] == "en" and g["kind"] == "discovery" and g["mode"] == "web")
        self.assertEqual((group["answers"], group["mentions"], group["recommendations"]), (3, 2, 1))
        self.assertEqual((group["errors"], group["no_answer"], group["wrong"], group["own_links"]), (1, 1, 1, 1))
        self.assertEqual(report["business"], "unmeasured")
        self.run_audit(answers=rows + row + "e1,recommend,external,wrong\n", invalid=True)
        self.run_audit(answers=rows.replace(",near,", ",other,"), invalid=True)
        self.run_audit(answers=rows.replace("absent,none,unknown", "absent,none,correct"), invalid=True)
        self.assertEqual(self.run_audit(answers=ANSWERS + row + "e1,error,unknown,unknown\n")["visibility"],
                         "unmeasured")

    def test_event_deduplication_and_missing_day(self):
        rows = ACTIVITY + "bookstore-1,2026-09-01,local,mixed,call_clicks,12,\n"
        self.assertEqual(self.run_audit(activity=rows)["business"], "unmeasured")
        event = "bookstore-1,2026-09-01,local,mixed,booking,1,b1\n"
        rows += event + event + "bookstore-1,2026-09-08,local,mixed,booking,0,\n"
        compare = ("--compare", "2026-09-01", "2026-09-08", "1")
        report = self.run_audit(*compare, activity=rows)
        by_metric = {r["metric"]: r for r in report["activity"]}
        self.assertEqual(by_metric["booking"]["total"], 1, "unique-booking")
        self.assertEqual(by_metric["booking"]["delta"], -1)
        self.assertIsNone(by_metric["call_clicks"]["after"])
        self.assertIsNone(by_metric["call_clicks"]["delta"])
        self.assertIsNone(self.run_audit(*compare[:-1], "2", activity=rows)["activity"][0]["delta"])
        self.run_audit(*compare, activity=rows + event.replace("local", "site"), invalid=True)
        self.run_audit(*compare, activity=rows + event.replace("b1", ""), invalid=True)
        self.run_audit(*compare, activity=rows + event.replace("09-01", "09-08").replace("b1", "b2"), invalid=True)
        self.run_audit(*compare, activity=rows.replace("12,", "-12,"), invalid=True)
        self.run_audit(*compare, activity=rows.replace("12,", "*,"), invalid=True)
        self.run_audit(*compare, activity=rows.replace("12,", "12,,"), invalid=True)
        self.run_audit(*compare[:-1], "8", activity=rows, invalid=True)
        self.run_audit("--compare", "2026-09-01", "2026-09-09", "1", activity=rows, invalid=True)

    def test_channel_segments_and_true_zero(self):
        rows = ACTIVITY + "".join(f"bookstore-1,2026-09-{d},local,{segment},views,{n},\n"
                                  for d, segment, n in (("01", "paid", 5), ("08", "paid", 7), ("01", "organic", 0)))
        results = self.run_audit("--compare", "2026-09-01", "2026-09-08", "1", activity=rows)["activity"]
        self.assertEqual({r["segment"]: (r["before"], r["delta"]) for r in results},
                         {"paid": (5, 2), "organic": (0, None)})

    def test_catalog_pilots_and_template(self):
        for name in ("local-seo", "search-specialist", "geo-visibility", "search-analytics"):
            self.assertTrue((CATALOG / name / "SKILL.md").samefile(PLUGIN / "skills" / name / "SKILL.md"))
        self.data = json.loads((CATALOG / "search-specialist/assets/location.json").read_text())
        self.assertEqual(self.run_audit()["visibility"], "unmeasured")
        locations = set()
        for name in ("gonzo-motors", "gonzo-gaming", "bufet-17"):
            self.data = json.loads((PILOTS / (name + ".json")).read_text())
            report = self.run_audit()
            locations.add(report["location"])
            self.assertIn("google-maps", report["missing_channels"])
            self.assertEqual(report["business"], "unmeasured")
            self.assertEqual(report["visibility"], "unmeasured")
            panel = self.run_audit("--panel", panel=True)
            self.assertEqual(len(panel), 8)
            self.assertEqual({(p["lang"], p["kind"]) for p in panel},
                             {(lang, kind) for lang in ("ru", "uz") for kind in ("discovery", "brand")})
            self.assertTrue(all(p["location"] == report["location"] and p["text"] for p in panel))
            if name == "gonzo-motors":
                self.assertEqual(report["facts"]["phone"]["status"], "conflict")
            elif name == "gonzo-gaming":
                self.assertEqual(report["facts"]["booking"]["status"], "missing")
            else:
                self.assertEqual(report["facts"]["booking"]["status"], "partial")
        self.assertEqual(len(locations), 3)
