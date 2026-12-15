"""Preserve valid history and refuse malformed records."""

import json
from pathlib import Path

from test_harness import ProjectFixture


class HistoryTests(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.package("test")
        self.base = self.commit()
        self.ledger = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])

    def record(self, task, outcome, evidence, *args, code=0):
        return self.quality(
            "record",
            task,
            outcome,
            "--base",
            self.base,
            "--evidence",
            evidence,
            "--corrections",
            "1",
            *args,
            code=code,
        )

    def test_outcomes_keep_review_and_owner_evidence(self):
        (self.src / "checkout.tsx").touch()
        self.submit(self.captured(self.base, ui=True))
        self.record("demo", "accepted", "a", "--owner-approved", "--independent-review", "peer")
        self.record("demo", "escaped", "b", "--issue", "discount")
        self.record("demo", "returned", "c", "--issue", "total")
        task = json.loads(self.ledger.read_text())["tasks"]["demo"]
        events = task["events"]
        self.assertEqual([x["evidence"] for x in events], ["a", "b", "c"])
        self.assertEqual(events[0]["independent_review"], "peer")
        self.assertTrue(events[0]["owner_approved"])
        self.assertFalse(events[-1]["owner_approved"])
        self.assertEqual(self.quality("report")["escaped"], 1)

    def test_previous_ledger_imports_only_known_evidence(self):
        self.submit(self.receipt(self.base, task="old"))
        self.record("old", "accepted", "acceptance", "--independent-review", "peer")
        state = json.loads(self.ledger.read_text())
        state.pop("reviews")
        original = state["tasks"]["old"]
        for field in ("owner_approved", "events", "issue", "review"):
            original.pop(field)
        self.ledger.write_text(json.dumps(state))
        self.record("old", "escaped", "qa", "--issue", "wrong-price")
        updated = json.loads(self.ledger.read_text())["tasks"]["old"]
        self.assertEqual(updated["events"][0], original)
        self.assertNotIn("owner_approved", updated["events"][0])

    def test_only_confirmed_tests_resolve_recurring_issues(self):
        for name in ("one", "two"):
            self.record(name, "returned", name, "--issue", "rounding")
        folder = self.root / "tests"
        folder.mkdir()
        (folder / "README.md").write_text("Notes")
        (folder / "test_round.py").write_text("def test_round(): assert round(2.2) == 2\n")
        with self.subTest("documentation"):
            self.quality("link", "rounding", "tests/README.md", code=2)
        with self.subTest("no evidence"):
            self.quality("link", "rounding", "tests/test_round.py", code=2)
        self.assertIn("rounding", self.check("--brief")["brief"])
        self.quality("link", "rounding", "tests/README.md", "--evidence", "suite-9", code=2)
        self.quality("link", "rounding", "tests/test_round.py", "--evidence", "suite-9")
        self.assertNotIn("rounding", self.check("--brief")["brief"])
        (folder / "test_round.py").unlink()
        self.assertIn("rounding", self.check("--brief")["brief"])

    def test_corrupt_history_is_read_only_and_brief_fails(self):
        for raw in (
            '{"tasks":[]}',
            '{"runs":[{}]}',
            "bad-json",
            '{"tasks":{"t":{}}}',
            '{"links":{"id":{"path":1}}}',
        ):
            with self.subTest(raw=raw):
                self.ledger.write_text(raw)
                self.record("demo", "accepted", "synthetic", code=2)
                self.assertEqual(raw, self.ledger.read_text())
                self.assertIn("error", self.quality("report", code=2))
                brief = self.check("--brief", code=2)
                self.assertNotIn("brief", brief)
                self.assertIn("history", brief["reason"].lower())
                self.assertIn("warning", self.check())
                self.assertEqual(raw, self.ledger.read_text())

    def test_truncated_event_history_cannot_overwrite_latest_evidence(self):
        self.record("demo", "accepted", "qa1")
        self.record("demo", "accepted", "qa2")
        state = json.loads(self.ledger.read_text())
        state["tasks"]["demo"]["events"].pop()
        original = json.dumps(state)
        self.ledger.write_text(original)
        self.record("demo", "escaped", "qa3", "--issue", "discount", code=2)
        self.quality("report", code=2)
        self.assertEqual(self.ledger.read_text(), original)

    def test_codex_keeps_history_warning_visible(self):
        self.ledger.write_text("invalid")
        (self.src / "file.py").touch()
        reply = self.stop(hook_event_name="Stop", session_id="codex")
        self.assertIn("metrics", reply["systemMessage"])
        self.assertIn("[passed]", reply["systemMessage"])
