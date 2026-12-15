"""The first read must be complete before decisions are supplied."""
import hashlib
import json
import os
import subprocess
import sys
from unittest.mock import patch

from test_progress import HOOKS, ProgressFixture, progress


class SpecPairTests(ProgressFixture):
    def setUp(self):
        super().setUp()
        self.draft = self.temp / "unshared-draft.md"
        self.draft.write_text("Пересчитать остаток один раз.\n", encoding="utf-8")

    def start_pair(self):
        self.start("Измени расчёт скидки")
        self.assertEqual(self.mark("status")["step"], "spec-read")

    def test_same_text_and_reader_required_before_edits(self):
        for codex in (True, False):
            self.client(codex)
            self.start_pair()
            self.mark("spec-review", "peer", "old-single-step", code=2)
            self.mark("spec-review", "peer", "early", str(self.draft), code=2)
            self.assertFalse(self.bash(f"python3 -B {HOOKS}/progress.py {self.task} spec-read peer r1 {self.draft}"))
            first = self.mark("spec-read", "peer", "r1", str(self.draft))
            self.assertEqual(first["step"], "spec-review")
            self.assertEqual(first["spec_read"]["draft"], hashlib.sha256(self.draft.read_bytes()).hexdigest())
            self.assertTrue(self.write(), "first-read-alone")
            self.mark("spec-review", "other", "r2", str(self.draft), code=2)
            self.mark("spec-review", "peer", "r1", str(self.draft), code=2)
            self.mark("spec-review", "peer", "r2", code=2)
            self.assertEqual(self.mark("status"), first)
            self.assertTrue(self.bash("touch src/early"))
            self.chat = "continued"
            self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
            self.assertEqual(self.mark("status"), first)
            self.assertEqual(self.mark("spec-review", "peer", "r2", str(self.draft))["step"], "implement")
            self.assertFalse(self.write())
            self.assertEqual(self.mark("status")["independent"], "pending")
            self.mark("spec-review", "peer", "r3", str(self.draft), code=2)
            history = "".join(p.read_text() for p in self.home.rglob("*.json"))
            self.assertNotIn(self.draft.name, history)
            self.assertNotIn("Пересчитать", history)

    def test_revised_draft_requires_fresh_read_and_new_report(self):
        self.start_pair()
        self.mark("spec-read", "qa1", "r1", str(self.draft))
        self.draft.write_text("Пересчитать остаток дважды.\n")
        self.mark("spec-review", "qa1", "r2", str(self.draft), code=2)
        self.mark("spec-read", "qa1", "r3", str(self.draft), code=2)
        self.mark("spec-read", "qa2", "r1", str(self.draft), code=2)
        self.assertTrue(self.write())
        self.mark("spec-read", "qa2", "r3", str(self.draft))
        self.mark("spec-review", "qa1", "r2", str(self.draft), code=2)
        self.assertTrue(self.write())
        self.mark("spec-review", "qa2", "r4", str(self.draft))
        self.assertFalse(self.write())

    def test_git_change_between_phases_blocks_second_step(self):
        self.start_pair()
        self.mark("spec-read", "qa", "r1", str(self.draft))
        self.screen.write_text("early")
        self.mark("spec-review", "qa", "r2", str(self.draft), code=2)
        self.assertTrue(self.write())

    def test_file_and_stdin_must_describe_the_same_draft(self):
        self.start_pair()
        self.mark("spec-read", "reader", "r1", str(self.draft))
        command = [sys.executable, "-B", HOOKS / "progress.py", self.task, "spec-review", "reader", "r2", "-"]
        data = self.draft.read_bytes()
        for content, code in ((data + b"changed", 2), (data, 0)):
            result = subprocess.run(command, input=content, capture_output=True, cwd=self.src,
                                    env=dict(self.env, CODEX_THREAD_ID=self.chat), timeout=15)
            self.assertEqual(result.returncode, code, result.stdout + result.stderr)
            self.assertEqual(self.write(), code != 0)
        self.assertEqual(json.loads(result.stdout)["step"], "implement")

    def test_read_before_new_screen_choice_does_not_count(self):
        self.start_pair()
        self.mark("spec-read", "reader", "r1", str(self.draft))
        self.ask("Сделай новый экран")
        self.options()
        self.ask("Выбираю второй")
        self.assertEqual(self.mark("status")["step"], "spec-read")
        self.mark("spec-review", "reader", "r2", str(self.draft), code=2)
        self.mark("spec-read", "reader", "r3", str(self.draft), code=2)
        self.mark("spec-read", "fresh", "r1", str(self.draft), code=2)
        self.assertTrue(self.write())
        self.mark("spec-read", "fresh", "r4", str(self.draft))
        self.assertEqual(self.mark("spec-review", "fresh", "r5", str(self.draft))["step"], "prototype")

    def test_retired_reader_and_report_cannot_return_after_handoff(self):
        self.start_pair()
        self.mark("spec-read", "qa1", "r1", str(self.draft))
        self.draft.write_text("Second version")
        self.mark("spec-read", "qa2", "r2", str(self.draft))
        self.chat = "continued"
        self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
        self.mark("spec-review", "qa2", "r1", str(self.draft), code=2)
        self.draft.write_text("Third version")
        self.mark("spec-read", "qa1", "r3", str(self.draft), code=2)
        self.mark("spec-read", "qa3", "r1", str(self.draft), code=2)
        self.assertTrue(self.write())
        self.mark("spec-read", "qa3", "r3", str(self.draft))
        self.mark("spec-review", "qa3", "r2", str(self.draft), code=2)
        self.mark("spec-review", "qa3", "r4", str(self.draft))
        self.assertFalse(self.write())

    def test_first_read_cannot_disappear_from_new_approval(self):
        self.start_pair()
        self.approve_spec("r2")
        with patch.dict(os.environ, self.env, clear=True):
            with progress.transaction(self.root) as (_, tasks):
                tasks[self.task].pop("spec_read")
        self.assertTrue(self.write())

    def test_old_approved_card_survives_and_pending_card_requires_both_steps(self):
        self.start_pair()
        with patch.dict(os.environ, self.env, clear=True):
            with progress.transaction(self.root) as (_, tasks):
                row = tasks[self.task]
                row.pop("spec_read", None)
            self.assertEqual(self.mark("status")["step"], "spec-read")
            with progress.transaction(self.root) as (_, tasks):
                row = tasks[self.task]
                row["spec"] = dict(reviewer="peer", receipt="legacy", snapshot=row["origin"]["snapshot"])
            self.assertEqual(self.mark("status")["step"], "implement")
            self.assertFalse(self.write())

    def test_legacy_prototype_needs_both_valid_approval_labels(self):
        self.start("Сделай новый экран оплаты")
        self.options()
        self.ask("Выбираю второй")
        for reviewer, receipt in (("", "review"), ("peer", None), ("bad id", "report"), ("peer", "review")):
            with patch.dict(os.environ, self.env, clear=True):
                with progress.transaction(self.root) as (_, tasks):
                    row = tasks[self.task]
                    row.pop("spec_read", None)
                    row["spec"] = dict(reviewer=reviewer, receipt=receipt, snapshot=row["origin"]["snapshot"])
            self.assertEqual(self.write(), (reviewer, receipt) != ("peer", "review"), "legacy approval")
        self.assertEqual(self.mark("status")["step"], "prototype")

    def test_empty_oversize_or_linked_draft_is_rejected(self):
        self.start_pair()
        for data in (b"\n  ", b"\xff", b"x" * (1024 * 1024 + 1)):
            self.draft.write_bytes(data)
            self.mark("spec-read", "peer", "r1", str(self.draft), code=2)
        self.draft.unlink()
        self.draft.symlink_to(self.src / "note")
        self.mark("spec-read", "peer", "r1", str(self.draft), code=2)
        self.assertEqual(self.mark("status")["step"], "spec-read")
