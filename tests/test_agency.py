"""Exercise the business analyst's offline comparison with synthetic aggregates."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SKILL = Path(__file__).resolve().parents[1] / "plugins/vibecode-harness/skills/business-analyst"
SCRIPT = SKILL / "scripts/compare.py"


def sample():
    before = dict(project="private-example", process="invoice", cohort="simple", method="manual-v1",
                  source="log-a", start="2026-10-05", end="2026-10-11", cases=10, seconds=3000,
                  errors=1, duplicates=0)
    after = dict(before, source="log-b", start="2026-10-19", end="2026-10-25", cases=20,
                 seconds=3600, errors=2)
    return dict(min_cases=10, target_seconds=180, before=before, after=after)


class AgencyComparison(unittest.TestCase):
    def compare(self, data, code=0):
        with tempfile.TemporaryDirectory() as work:
            proc = subprocess.run([sys.executable, "-IB", str(SCRIPT)], cwd=work, text=True,
                                  input=json.dumps(data), capture_output=True, timeout=5)
            self.assertEqual(list(Path(work).iterdir()), [])
        self.assertNotIn("private-example", proc.stdout + proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(proc.returncode, code, proc.stderr)
        if code == 2:
            self.assertFalse(proc.stdout)
            self.assertTrue(proc.stderr)
            return
        return json.loads(proc.stdout)

    def test_compare_per_operation_including_equal_error_rates_at_different_volumes(self):
        result = self.compare(sample())
        self.assertEqual(result["status"], "observed_target_met")
        self.assertEqual((result["before"]["seconds_per_case"], result["after"]["seconds_per_case"]),
                         (300, 180))
        self.assertEqual(result["after"]["error_percent"], 10)
        self.assertEqual(result["seconds_saved_per_case"], 120)
        self.assertEqual(result, self.compare(sample()))

    def test_faster_with_more_errors_or_a_duplicate_does_not_meet_goal(self):
        for change, issue in [({"errors": 3}, "error_rate_increased"), ({"duplicates": 1}, "duplicates"),
                              ({"seconds": 3601}, "above_target")]:
            data = sample()
            data["after"].update(change)
            result = self.compare(data, 1)
            self.assertEqual(result["status"], "target_missed")
            self.assertIn(issue, result["issues"])
        data = sample()
        data["before"]["seconds"] = 1800
        self.assertIn("no_time_gain", self.compare(data, 1)["issues"])

    def test_no_claim_when_evidence_is_missing_or_not_comparable(self):
        for key in ("before", "after"):
            data = sample()
            data[key] = None
            self.assertEqual(self.compare(data, 1)["issues"], ["missing_" + key])
        for change in ({"project": "another"}, {"process": "order"}, {"cohort": "large"},
                       {"method": "wall-clock"}, {"start": "2026-10-11", "end": "2026-10-17"},
                       {"end": "2026-10-26"}, {"cases": 9}):
            data = sample()
            data["after"].update(change)
            result = self.compare(data, 1)
            self.assertEqual(result["status"], "insufficient")
            self.assertNotIn("seconds_saved_per_case", result)

    def test_reject_invalid_aggregates_without_echoing_input(self):
        for change in ({"cases": 0}, {"errors": 21}, {"duplicates": -1}, {"seconds": True},
                       {"seconds": float("nan")}, {"source": ""}, {"start": "2026-10-26"},
                       {"end": "private-example"}, {"notes": "private-example"}):
            data = sample()
            data["after"].update(change)
            self.compare(data, 2)
        for key, value in (("min_cases", 0), ("target_seconds", -1), ("before", [])):
            self.compare({**sample(), key: value}, 2)

    def test_example_as_published(self):
        guide = (SKILL / "references/engagement.md").read_text()
        example = json.loads(guide.split("```json\n", 1)[1].split("```", 1)[0])
        self.assertEqual(self.compare(example)["status"], "observed_target_met")
        counterexample = deepcopy(example)
        counterexample["after"]["duplicates"] = 1
        self.assertEqual(self.compare(counterexample, 1)["issues"], ["duplicates"])
