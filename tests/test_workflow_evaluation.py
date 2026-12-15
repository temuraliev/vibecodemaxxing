"""An owner's acceptance, appropriate tools and observed work are different signals."""

import copy
import hashlib
import json
import runpy
import sys

from test_harness import ProjectFixture, ROOT

SCRIPT = ROOT / "scripts/evaluate-harness.py"


class WorkflowEvaluation(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.api = runpy.run_path(str(SCRIPT))
        self.rows = self.api["template"]()
        for name, row in self.rows.items():
            row.update(skills=self.api["CASES"][name][1][:], passed=True, corrections=0,
                       evidence="observed by reviewer")

    def test_inflated_list_cannot_pass(self):
        self.longMessage = False
        self.assertTrue(all(x["routed"] for x in self.api["score"](self.rows).values()))
        for row in self.rows.values():
            row["skills"] = ["bootstrap-agents-md", "workflow-architect", "spec-interview",
                             "frontend-design", "plan-tdd", "systematic-debug",
                             "react-nextjs-best-practices", "verify-ui", "diff-review",
                             "session-handoff"]
        self.assertFalse(any(x["routed"] for x in self.api["score"](self.rows).values()),
                         "inflated-skills")

    def test_unknown_duplicate_and_reversed_first_use(self):
        for skills in [["frontend-design", "bogus"], ["frontend-design"] * 2,
                       ["verify-ui", "frontend-design"], ["frontend-design", "systematic-debug"]]:
            self.rows["new-screen"]["skills"] = skills
            out = self.api["score"](self.rows)["new-screen"]
            self.assertFalse(out["routed"], skills)
            self.assertTrue(out["passed"])
        self.rows["new-screen"]["skills"] = ["spec-interview", "frontend-design", "verify-ui"]
        self.assertTrue(self.api["score"](self.rows)["new-screen"]["routed"])

    def test_discount_needs_draft_review_before_ui(self):
        for names, accepted in [
                (["systematic-debug", "diff-review", "verify-ui"], True),
                (["systematic-debug", "verify-ui", "diff-review"], False),
                (["systematic-debug"], False),
                (["systematic-debug", "diff-review"], False)]:
            self.rows["discount"]["skills"] = names
            result = self.api["score"](self.rows)["discount"]
            self.assertEqual(result["routed"], accepted, names)
            self.assertTrue(result["passed"])

    def test_choice_before_code_and_materials_are_separate_from_acceptance(self):
        events = []
        for step in ["requirements", "options", "choice", "prototype", "prototype-ui", "reference"]:
            artifact = self.temp / (step + ".txt")
            artifact.write_text("reviewed " + step)
            events.append(dict(step=step, file=artifact.name,
                               sha256=hashlib.sha256(artifact.read_bytes()).hexdigest()))
        screen = self.rows["new-screen"]
        screen.update(skills=["frontend-design", "verify-ui"], observations=events)
        before, after = self.temp / "a.json", self.temp / "b.json"
        before.write_text(json.dumps(self.rows))
        screen["observations"] = events[:2] + [events[3], events[2]] + events[4:]
        after.write_text(json.dumps(self.rows))
        command = [sys.executable, "-B", SCRIPT]
        result = self.invoke([*command, before, after], code=1)["new-screen"]
        self.assertEqual(result["regressions"], ["documented"])
        self.assertTrue(result["after"]["passed"])
        self.assertIn("choice", result["after"]["gap"])
        screen["observations"] = events
        self.assertTrue(self.api["score"](self.rows, self.temp)["new-screen"]["documented"])
        for change in (events[:-1], events + [events[0]],
                       [dict(events[0], file="../x")] + events[1:],
                       [dict(events[1], step=events[0]["step"])] + events[1:]):
            screen["observations"] = change
            self.assertFalse(self.api["score"](self.rows, self.temp)["new-screen"]["documented"])
        screen["observations"] = events
        (self.temp / "choice.txt").write_text("replaced")
        self.assertFalse(self.api["score"](self.rows, self.temp)["new-screen"]["documented"])

    def test_old_reports_do_not_gain_unobserved_actions(self):
        old = copy.deepcopy(self.rows)
        for row in old.values():
            row.pop("observations", None)
        for result in self.api["score"](old).values():
            self.assertTrue(result["routed"])
            self.assertFalse(result["documented"])
            self.assertTrue(result["gap"])
