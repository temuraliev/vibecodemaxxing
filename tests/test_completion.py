"""Public checkpoints and Stop on disposable task and decision stores."""
import json
from pathlib import Path
from unittest.mock import patch

from test_progress import HOOKS, ProgressFixture


class CompletionTests(ProgressFixture):
    def begin(self, codex=True):
        self.client(codex)
        self.start("Измени расчёт скидки")
        for action in ("finish", "check"):
            self.mark(action, code=2)
        self.approve_spec("spec")
        self.price = self.src / "price.py"
        self.price.write_text("price = 2")
        self.key = "decision-" + str(codex)

    def review(self, **kw):
        self.submit(self.receipt(self.base, self.key, task=self.task, **kw))

    def test_partial_stop_cannot_finish_task(self):
        for codex in (True, False):
            self.begin(codex)
            self.end_turn()
            self.ask("Продолжай")
            note = self.root / "README.md"
            note.write_text("new notes")
            self.review()
            event = self.end_turn()
            self.assertIn(self.key, str(event))
            current = self.mark("status")
            self.assertEqual(current["step"], "checks")
            self.assertFalse(current["full_check"])
            self.mark("finish", code=2)
            result = self.mark("check")
            self.assertTrue(result["full_check"])
            self.assertEqual(result["step"], "ready")
            self.assertEqual(result["independent"], "supplied")
            self.mark("finish")
            note.unlink()
            self.price.unlink()

    def test_review_only_turn_finish_and_history(self):
        for codex in (True, False):
            self.begin(codex)
            self.end_turn()
            self.assertEqual(self.mark("status")["step"], "review")
            self.mark("finish", code=2)
            self.assertIn("независимое ревью", self.ask("Продолжай"))
            self.review()
            event = self.end_turn()
            self.assertIn("skipped", str(event))
            self.assertIn(self.key, str(event))
            self.assertIn("Можно завершить", str(event))
            self.assertIn(self.key, self.ask("Как статус?"))
            done = self.mark("finish")
            self.assertEqual(done["step"], "done")
            self.assertFalse(done["accepted"])
            self.assertFalse(done["authorizes_actions"])
            self.assertEqual(self.mark("finish"), done)
            final = self.end_turn()
            self.assertIn("Задача завершена", str(final))
            self.assertIn(self.key, str(final))
            self.assertNotIn(self.key, str(self.end_turn()))
            command = f"python3 -B {HOOKS}/progress.py {self.task} status"
            self.assertFalse(self.bash(command))
            self.assertTrue(self.bash(command + " && echo more"))
            self.assertNotIn(self.task, self.ask("Продолжай"))
            self.ask("отмени задачу " + self.task)
            self.assertIn("завершена", self.ask("Продолжи задачу " + self.task))
            self.price.write_text("later")
            self.assertEqual(self.mark("status"), done)
            self.assertEqual(self.quality("report")["tasks"], 0)
            self.assertFalse(self.quality("report")["releases"]["open"])
            self.chat = "different"
            self.assertTrue(self.bash(command))
            self.mark("finish", code=2)
            self.assertIn("завершена", self.ask("Продолжи задачу " + self.task))
            self.assertFalse(self.write())
            self.price.unlink()

    def test_finish_never_replays_previous_confirmation_for_another_turn_or_version(self):
        for codex in (True, False):
            self.begin(codex)
            self.review()
            self.mark("check")
            self.mark("finish")
            if codex:
                self.price.write_text("price = 8")
            else:
                self.ask("Расскажи о проекте")
            self.assertNotIn(self.key, str(self.end_turn()))
            self.price.unlink()

    def test_superseded_returned_and_corrupt_evidence(self):
        self.begin()
        self.review()
        self.assertEqual(self.mark("check")["step"], "ready")
        self.quality("record", self.task, "returned", "--base", self.base, "--issue", "wrong",
                     "--corrections", "1", "--evidence", "example")
        self.assertEqual(self.mark("status")["review_status"], "invalid")
        self.mark("finish", code=2)
        self.submit(dict(self.receipt(self.base, "reject", task=self.task, previous=self.key),
                         verdict="blocked"))
        self.assertEqual(self.mark("status")["step"], "revise")
        self.mark("finish", code=2)
        self.submit(self.receipt(self.base, "approve", task=self.task, previous="reject"))
        self.assertEqual(self.mark("status")["review_id"], "approve")
        ledger = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
        ledger.write_text("{bad")
        self.assertEqual(self.mark("status")["step"], "blocked")
        self.mark("finish", code=2)
        self.assertEqual(ledger.read_text(), "{bad")

    def test_wrong_task_or_self_review_does_not_count(self):
        self.begin()
        other = self.receipt(self.base, "elsewhere", task="other")
        self.submit(other, code=2)
        # A previous review may already exist in a shared journal from another checkout.
        with patch.dict(self.env, HOME=str(self.temp / "different")):
            self.submit(other)
        self.assertEqual(self.mark("check")["step"], "review")
        self.mark("link-review", "other", code=2)
        self.review(independent=False)
        self.assertIsNone(self.mark("status")["review_id"])
        self.assertNotIn("supplied", str(self.end_turn()))
        self.mark("finish", code=2)

    def test_head_index_and_restored_work(self):
        self.begin()
        self.review()
        self.mark("check")
        self.git("add", "src/price.py")
        self.assertEqual(self.mark("status")["review_status"], "stale")
        self.mark("finish", code=2)
        self.git("restore", "--staged", "src/price.py")
        self.assertFalse(self.mark("status")["full_check"])
        self.mark("check")
        self.price.write_text("price = 3")
        self.assertEqual(self.mark("status")["step"], "checks")
        self.price.write_text("price = 2")
        self.mark("finish", code=2)
        self.mark("check")
        self.git("commit", "-q", "--allow-empty", "-m", "heading only")
        self.assertEqual(self.mark("status")["review_status"], "stale")
        self.mark("finish", code=2)
        self.git("switch", "-q", "-c", "different")
        self.mark("finish", code=2)

    def test_transfer_during_check_cannot_save_or_finish(self):
        self.begin()
        self.review()

        def move(*args, **kwargs):
            self.chat = "two"
            self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
            return dict(status="passed", checks=[dict(status="passed")], reason="passed")

        with patch("verification.verify", move):
            self.mark("check", code=2)
        self.assertFalse(self.mark("status")["full_check"])
        self.mark("finish", code=2)
        self.mark("check")
        self.chat = "one"
        self.mark("finish", code=2)
        self.chat = "two"
        self.assertEqual(self.mark("finish")["step"], "done")

    def test_failed_or_skipped_run_cannot_replace_verification(self):
        self.begin()
        self.review()
        self.mark("check")
        for status, code in (("skipped", 2), ("failed", 1)):
            with patch("verification.verify", return_value=dict(status=status, reason="fixture failure")):
                event = self.mark("check", code=code)
            self.assertFalse(event["full_check"])
            self.mark("finish", code=2)

    def test_legacy_record_requires_link_and_fresh_full_check(self):
        self.begin()
        self.end_turn()
        legacy = self.receipt(self.base, "peer", task="legacy")
        self.submit(legacy, code=2)
        file, = self.home.rglob("*.json")
        state = json.loads(file.read_text())
        old = state["tasks"][self.task]
        old.pop("journal")
        old.pop("checked_version")
        file.write_text(json.dumps(state))
        self.submit(legacy)
        self.assertEqual(self.mark("status")["checks"], "passed")
        self.assertIsNone(self.mark("status")["review_id"])
        self.mark("link-review", "wf-" + "1" * 16, code=2)
        self.mark("link-review", "unknown", code=2)
        self.assertEqual(self.mark("link-review", "legacy")["step"], "checks")
        self.mark("link-review", "legacy", code=2)
        self.mark("finish", code=2)
        self.mark("check")
        self.assertEqual(self.mark("finish")["review_id"], "peer")

    def test_ui_needs_owner_and_revalidated_evidence(self):
        self.start()
        self.options()
        self.ask("давай второй")
        self.mark("check", code=2)
        self.mark("finish", code=2)
        self.screen.write_text("a")
        version = self.mark("status")["snapshot"]
        self.view("mobile", version)
        self.view("desktop", version)
        self.mark("finish", code=2)
        self.ask("утверждаю эталон")
        self.submit(self.captured(self.base, "ui", task=self.task, ui=True))
        self.assertEqual(self.mark("check")["step"], "acceptance")
        self.mark("finish", code=2)
        self.quality("record", self.task, "accepted", "--base", self.base, "--review", "ui",
                     "--corrections", "0", "--evidence", "owner", "--owner-approved")
        self.assertEqual(self.mark("status")["step"], "accepted")
        shot = self.materials / "mobile.png"
        data = shot.read_bytes()
        shot.unlink()
        self.mark("finish", code=2)
        shot.write_bytes(data)
        self.assertTrue(self.mark("finish")["accepted"])
