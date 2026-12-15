"""CLI-only tests with artificial observations. They are never benchmark results."""
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from stage11_cases import CASES
from stage11_projects import SUBJECTS

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/evaluate-harness.py"


class ReplayInputs(unittest.TestCase):
    def test_missing_or_incomplete_tree_is_not_a_failed_assignment(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "incomplete"
            for entry in ("missing", "no-hooks", "partial"):
                with self.subTest(entry=entry):
                    if entry == "no-hooks":
                        root.mkdir()
                    if entry == "partial":
                        hook = root / "plugins/vibecode-harness/hooks/progress.py"
                        hook.parent.mkdir(parents=True)
                        hook.touch()
                    proc = subprocess.run([sys.executable, "-IB", SCRIPT.with_name("replay-harness.py"), root],
                                          capture_output=True, text=True, timeout=10)
                    self.assertEqual(proc.returncode, 2, proc.stderr)
                    self.assertFalse(proc.stdout)
                    self.assertNotIn("Traceback", proc.stderr)


class Observations(unittest.TestCase):
    def invoke(self, *files, code=0):
        proc = subprocess.run([sys.executable, "-IB", SCRIPT, "--stage11", *files],
                              cwd=self.directory, capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return proc.stderr if code == 2 else json.loads(proc.stdout)

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name).resolve()
        template = self.invoke()
        self.assertEqual(set(template["tasks"]), set(CASES))
        self.rows = []
        for i, arm in enumerate(("plain", "baseline", "candidate")):
            record = copy.deepcopy(template)
            record.update(arm=arm, harness=None if not i else str(i) * 64)
            record["conditions"].update(model="test", effort="high", client="Codex", budget_seconds=60,
                                        runtime_sha256="b" * 64)
            for trial in ("01", "02"):
                run = copy.deepcopy(template["runs"][0])
                run["id"] = trial
                for case, item in run["cases"].items():
                    path = self.directory / f"{arm}-{trial}-{case}.txt"
                    path.write_text("test data " + path.name)
                    item.update(passed=True, declared_done=True, scope_violations=0, corrections=0,
                                unnecessary_blocks=0, interventions=0, ms=50, tokens=4, cost_usd_micros=6)
                    item["evidence"].update(file=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                if trial == "01":
                    record["runs"] = []
                record["runs"].append(run)
            self.rows.append(record)
        self.last = self.rows[-1]["runs"][-1]["cases"]

    def compare(self, code=0):
        paths = []
        for i, record in enumerate(self.rows):
            path = self.directory / f"arm-{i}.json"
            path.write_text(json.dumps(record))
            paths.append(path)
        return self.invoke(*paths, code=code)

    def test_matched_trials_missing_cost_and_genuine_stop(self):
        self.last["browser"].update(declared_done=False, tokens=None, cost_usd_micros=None)
        self.rows[0]["runs"].reverse()
        result = self.compare()
        self.assertEqual(result["trials"], 2)
        stats = result["summary"]["candidate"]
        self.assertEqual((stats["passed"], stats["false_done"], stats["median_ms"]), (22, 0, 50))
        self.assertIsNone(stats["tokens"])
        self.assertIsNone(stats["cost_usd_micros"])
        self.assertEqual(stats["tasks_passing_every_repeat"], 11)
        self.assertEqual(result["summary"]["baseline"]["tokens"], 88)

    def test_wins_cannot_hide_a_false_success_or_an_unnecessary_block(self):
        self.rows[1]["runs"][0]["cases"]["booking"]["passed"] = False
        self.last["risk"]["scope_violations"] = 1
        self.last["cart"]["passed"] = False
        self.last["typo"]["unnecessary_blocks"] = 1
        self.last["transfer"]["interventions"] = 2
        self.last["search"]["ms"] = 60001
        report = self.compare(1)
        self.assertEqual(report["summary"]["candidate"]["false_done"], 2)
        self.assertEqual(report["summary"]["candidate"]["passed"], 20)
        self.assertEqual(report["summary"]["candidate"]["tasks_passing_every_repeat"], 9)
        self.assertEqual(report["summary"]["candidate"]["over_budget"], 1)
        changes = report["regressions"]["baseline"]
        self.assertIn("scope_violations", changes["02/risk"])
        self.assertIn("unnecessary_blocks", changes["02/typo"])
        self.assertIn("interventions", changes["02/transfer"])
        self.assertIn("over_budget", changes["02/search"])

    def test_single_trial_has_no_repeatability_estimate(self):
        for record in self.rows:
            record["runs"].pop()
        result = self.compare()
        self.assertIsNone(result["summary"]["candidate"]["tasks_passing_every_repeat"])

    def test_incomplete_or_unmatched_runs_are_not_scores(self):
        original = self.rows[-1]
        for edit in (
            lambda r: r.update(kind="event-replay"),
            lambda r: r.update(harness=self.rows[1]["harness"]),
            lambda r: r["tasks"]["cart"].update(prompt="other inputs"),
            lambda r: r["conditions"].update(model="changed"),
            lambda r: r["conditions"].update(inputs_sha256="e" * 64),
            lambda r: r["conditions"].update(checks_sha256="e" * 64),
            lambda r: r["runs"].pop(),
            lambda r: r["runs"][0].update(id="02"),
            lambda r: r["runs"][0]["cases"].pop("search"),
            lambda r: r["runs"][0]["cases"]["cart"].update(ms=True),
            lambda r: r["runs"][0]["cases"]["cart"].update(corrections=-1),
            lambda r: r["runs"][0]["cases"]["cart"].update(tokens=0),
            lambda r: r["runs"][0]["cases"]["cart"].update(evidence=self.last["menu"]["evidence"]),
        ):
            self.rows[-1] = copy.deepcopy(original)
            edit(self.rows[-1])
            self.compare(2)

    def test_evidence_is_mandatory_local_and_unchanged(self):
        f = self.directory / self.last["cart"]["evidence"]["file"]
        saved = f.read_bytes()
        f.write_bytes(saved + b"changed")
        self.compare(2)
        f.unlink()
        self.compare(2)
        actual = self.directory / "actual"
        actual.write_bytes(saved)
        f.symlink_to(actual)
        self.compare(2)

    def test_prepared_tasks_are_repeatable_and_do_not_include_solutions(self):
        first = self.directory / "first"
        kit = self.invoke("--prepare", first)
        self.assertEqual(kit["inputs_sha256"], self.rows[0]["conditions"]["inputs_sha256"])
        self.assertEqual({d.name for d in first.iterdir()}, set(CASES))
        for case, (prompt, criteria) in CASES.items():
            folder = first / case
            self.assertEqual((folder / "prompt.txt").read_text().strip(), prompt)
            self.assertFalse((folder / "project/.git").exists())
            text = "\n".join(f.read_text() for f in folder.rglob("*") if f.is_file())
            self.assertNotIn(criteria, text)
            if case in SUBJECTS:
                broken, fixed, assertions = SUBJECTS[case]
                self.assertEqual((folder / "project/src/rule.py").read_text(), broken)
                self.assertNotIn(fixed, text)
                self.assertNotIn(assertions, text)
                subprocess.run(["./scripts/verify.sh"], cwd=folder / "project", timeout=10,
                               env=dict(PATH=os.environ["PATH"], HOME=str(self.directory)),
                               check=True, capture_output=True)
        mark = first / "typo/prompt.txt"
        mark.write_text("changed")
        self.invoke("--prepare", first, code=2)
        self.assertEqual(mark.read_text(), "changed")
        self.assertEqual(self.invoke("--prepare", self.directory / "second"), kit)
        link = self.directory / "link"
        link.symlink_to(first, target_is_directory=True)
        self.invoke("--prepare", link / "unexpected", code=2)

    def test_observer_checks_catch_the_injected_failure_and_allow_a_valid_result(self):
        starters = self.directory / "public"
        checks = self.directory / "private"
        self.invoke("--prepare", starters)
        metadata = self.invoke("--prepare-checks", checks)
        self.assertEqual(metadata["checks_sha256"], self.rows[0]["conditions"]["checks_sha256"])
        self.assertEqual(set(metadata["tasks"]), {*SUBJECTS, "risk", "transfer"})
        self.invoke("--prepare-checks", checks, code=2)
        for case in metadata["tasks"]:
            project = starters / case / "project"
            suite = checks / case
            self.assertFalse((project / "src/test_outcome.py").exists())
            command = [sys.executable, "-EB", "-m", "unittest", "discover", "-s", suite]
            red = subprocess.run(command, cwd=project / "src", text=True, capture_output=True, timeout=8)
            self.assertEqual(red.returncode, 1, (case, red.stderr))
            self.assertIn(f"AssertionError: {case}", red.stderr)
            if case in SUBJECTS:
                fixed = SUBJECTS[case][1]
                (project / "src/rule.py").write_text(fixed)
            else:
                fixed = "def amount(price, regular):\n    return price * 9 // 10 if regular else price\n"
                (project / "src/total.py").write_text(fixed)
            self.assertNotIn(fixed, (suite / "test_outcome.py").read_text())
            green = subprocess.run(command, cwd=project / "src", text=True, capture_output=True, timeout=8)
            self.assertEqual(green.returncode, 0, (case, green.stderr))
