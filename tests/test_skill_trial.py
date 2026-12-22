"""Replay a confirmed issue with identical inputs and an unaffected control."""
import json
from pathlib import Path
import subprocess
import sys

import test_skill_feedback as feedback
from test_harness import HOOKS, ProjectFixture


class SkillTrial(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.package("test")
        self.base = self.commit()
        self.ledger = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
        self.gap = ("--skill", "plan-tdd", "--gap", "retry")

    record = feedback.SkillFeedback.record
    propose = feedback.SkillFeedback.propose

    def trial(self, bad=False, control=True, error=False):
        proposal = self.propose()
        runner = self.temp / "trial"
        runner.write_text("""#!/usr/bin/env python3
import json, sys
d = json.load(sys.stdin)
assert set(d) == {"instructions", "input"}
new = "Повтори запрос после потери" in d["instructions"]
answer = new and (d["input"] == "retry" or BAD)
print(json.dumps(dict(answer=answer, tokens=len(d["instructions"]), usd_micros=None)))
""".replace("BAD", str(bad)))
        runner.chmod(0o700)
        cases = [dict(evidence=proposal["example"], input="retry", expected=True)]
        if control:
            cases.append(dict(evidence=None, input="fresh", expected=False))
        before = self.ledger.read_bytes()
        result = subprocess.run([sys.executable, "-IB", str(HOOKS.parent / "tools/skill_trial.py"),
                                 proposal["id"], "--runner", str(runner)], cwd=self.src, env=self.env,
                                input=json.dumps(cases), text=True, capture_output=True, timeout=10)
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assertEqual(result.returncode, 2 if error else 0, result.stderr)
        if not error:
            return json.loads(result.stdout)

    def test_candidate_improves_but_does_not_apply(self):
        report = self.trial()
        self.assertEqual(report["recommendation"], "review")
        self.assertEqual([report["variants"][k]["passed"] for k in ("none", "current", "candidate")], [1, 1, 2])
        self.assertFalse(report["applied"])
        self.assertIn("Повтори", report["suggestion"])
        self.assertIsNone(report["variants"]["current"]["usd_micros"])
        self.assertGreater(report["variants"]["current"]["elapsed_ms"], 0)

    def test_regression_on_control_rejects_candidate(self):
        self.assertEqual(self.trial(bad=True)["recommendation"], "keep")

    def test_no_control_no_promotion(self):
        self.trial(control=False, error=True)
