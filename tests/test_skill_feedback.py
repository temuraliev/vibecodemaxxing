"""Feedback follows confirmed outcomes, independently from test coverage."""

import json
from pathlib import Path

from test_harness import ProjectFixture


class SkillFeedback(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.package("test")
        self.base = self.commit()
        self.ledger = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
        self.gap = ("--skill", "plan-tdd", "--gap", "retry")

    def record(self, name, evidence, *, outcome="returned", tags=None, code=0):
        issue = () if outcome == "accepted" else ("--issue", "duplicate-booking")
        return self.quality("record", name, outcome, "--base", self.base, "--corrections", "1",
                            "--evidence", evidence, *issue, *(self.gap if tags is None else tags), code=code)

    def propose(self):
        self.record("one", "report1")
        return self.record("two", "report2", outcome="escaped")["skill_proposals"][0]

    def test_two_tasks_after_acceptance_and_link_are_still_a_skill_signal(self):
        self.assertFalse(self.record("one", "report1")["skill_proposals"])
        self.assertFalse(self.record("one", "report2")["skill_proposals"])
        self.record("one", "accepted1", outcome="accepted", tags=())
        self.record("two", "report3", outcome="escaped")
        (self.src / "test_booking.py").write_text("def test_retry(): pass")
        report = self.quality("link", "duplicate-booking", "src/test_booking.py", "--evidence", "run1")
        self.assertEqual(report["lessons"][0]["action"], "linked")
        proposal, = report["skill_proposals"]
        self.assertEqual((proposal["skill"], proposal["gap"], proposal["tasks"]), ("plan-tdd", "retry", 2))
        self.assertIn("повтор", proposal["suggestion"].lower())
        self.assertIn("report1", proposal["examples"])
        before = self.ledger.read_bytes()
        brief = self.check("--brief")["brief"]
        self.assertIn(proposal["id"], brief)
        self.assertIn("plan-tdd", brief)
        self.assertIn("report1", brief)
        self.assertIn("retry", brief)
        self.assertIn("Сравни", proposal["comparison"])
        self.assertEqual(before, self.ledger.read_bytes())

    def test_different_causes_and_duplicate_evidence_do_not_combine(self):
        self.record("one", "report1")
        self.record("two", "report1")
        self.record("three", "report3", tags=("--skill", "diff-review", "--gap", "retry"))
        self.record("four", "report4", tags=("--skill", "plan-tdd", "--gap", "boundary"))
        self.record("five", "report5", tags=())
        self.assertFalse(self.quality("report")["skill_proposals"])

    def test_duplicate_evidence_cannot_move_the_original_report_to_an_earlier_task(self):
        proposal = self.propose()
        report = self.record("one", "report2")
        self.assertEqual(report["skill_proposals"], [proposal])
        self.assertEqual(proposal["examples"]["report2"]["task"], "two")
        self.quality("skill-review", proposal["id"], "dismissed", "--evidence", "unrelated")
        self.assertFalse(self.record("two", "report1")["skill_proposals"])

    def test_only_confirmed_failures_take_attribution(self):
        for tags in (("--skill", "plan-tdd"), ("--gap", "retry"),
                     ("--skill", "missing", "--gap", "retry"), (*self.gap[:2], "--gap", "other")):
            self.record("one", "reported", tags=tags, code=2)
        self.record("one", "accepted", outcome="accepted", code=2)
        self.assertFalse(self.ledger.exists())

    def test_review_binds_an_example_and_requires_approval_and_distinct_runs(self):
        proposal = self.propose()
        cmd = ("skill-review", proposal["id"], "applied", "--evidence", "approval")
        runs = ("--example", "report1", "--before-run", "base", "--after-run", "candidate")
        saved = self.ledger.read_bytes()
        for args in ((), runs, ("--owner-approved", *runs[:-1], "base"),
                     ("--owner-approved", "--example", "unseen", *runs[2:])):
            self.quality(*cmd, *args, code=2)
            self.assertEqual(self.ledger.read_bytes(), saved)
        result = self.quality(*cmd, *runs, "--owner-approved")
        self.assertFalse(result["skill_proposals"])
        self.assertEqual(result["skill_reviews"][-1]["outcome"], "applied")
        self.assertFalse(self.record("one", "report1")["skill_proposals"])
        reopened, = self.record("three", "report3")["skill_proposals"]
        self.assertNotEqual(proposal["id"], reopened["id"])
        self.assertTrue(reopened["recheck"])
        self.assertIn("пример report3", self.check("--brief")["brief"])
        # A burst of observations can share one second. Evidence identities must still distinguish them.
        state = json.loads(self.ledger.read_text())
        second = state["skill_reviews"][0]["at"] // 10**9
        for task in state["tasks"].values():
            for event in [task, *task["events"]]:
                event["at"] = second
        self.ledger.write_text(json.dumps(state))
        self.assertEqual(self.quality("report")["skill_proposals"], [reopened])

    def test_stale_review_refused_and_dismissal_keeps_product_lesson(self):
        previous = self.propose()
        current, = self.record("three", "report3")["skill_proposals"]
        decision = ("dismissed", "--evidence", "already-automated")
        self.quality("skill-review", previous["id"], *decision, code=2)
        report = self.quality("skill-review", current["id"], *decision)
        self.assertFalse(report["skill_proposals"])
        self.assertEqual(report["lessons"][0]["action"], "add regression test")

    def test_incident_survives_recovery(self):
        self.quality("release", "r1", "deployed", "--revision", self.base,
                     "--signal", "bookings", "--rollback", "prev", "--evidence", "released")
        self.quality("release", "r1", "healthy", "--evidence", "healthy", *self.gap, code=2)
        self.quality("release", "r1", "regressed", "--evidence", "incident1",
                     "--issue", "duplicate-booking", *self.gap)
        recovered = self.quality("release", "r1", "healthy", "--evidence", "recovered")
        proposal, = recovered["skill_proposals"]
        self.assertEqual((proposal["tasks"], proposal["incidents"]), (0, 1))

    def test_corrupt_review_history_cannot_be_overwritten(self):
        self.propose()
        state = json.loads(self.ledger.read_text())
        state["skill_reviews"] = [{"outcome": "applied"}]
        raw = json.dumps(state)
        self.ledger.write_text(raw)
        self.assertIn("history", self.quality("report", code=2)["error"])
        self.record("three", "report3", code=2)
        self.assertEqual(self.ledger.read_text(), raw)

    def test_plan_and_brief_guide_search_without_running_it(self):
        page = self.src / "price.py"
        page.write_text("price = 4")
        plan = self.check("--plan")
        self.assertTrue(plan["counterexamples"])
        self.assertIn("counterexamples.py", self.check("--brief")["brief"])
        self.assertNotIn("counterexamples", self.check("--plan", "--changed", "notes.md"))
        self.assertFalse((self.root / "ran").exists())
        self.assertFalse(self.ledger.exists())
        self.assertEqual(self.stop()["status"], "passed")
        self.assertIn("[passed]", self.stop(hook_event_name="Stop", session_id="codex")["systemMessage"])
        self.assertFalse(self.quality("report")["skill_proposals"])

    def test_suggest_replay_across_entries_from_the_actual_scenario(self):
        config = self.root / ".vibecode/scenarios.json"
        config.parent.mkdir()
        entries = ["kiosk", "mobile"]
        case = {"id": "reserve", "when": "one seat", "expect": "one number", "state": "one charge",
                "tests": {entry: {"classname": "Desk", "name": entry} for entry in entries}}
        config.write_text(json.dumps({"flows": [{"entries": entries, "cases": [case]}]}))
        self.assertIn("reserve — попробуй один ключ через kiosk, затем через mobile",
                      self.check("--brief")["brief"])
        self.assertFalse((self.root / "ran").exists())
