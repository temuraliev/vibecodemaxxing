"""Reproduce the inconsistent Stop notification with real disposable review records."""
from test_progress import ProgressFixture


class ReviewStatus(ProgressFixture):
    def test_current_independent_review_is_visible_at_stop(self):
        missing = []
        for codex in (True, False):
            self.client(codex)
            self.chat = "check-" + str(codex)
            self.start("Измени расчёт скидки")
            self.approve_spec("spec")
            source = self.src / "price.py"
            source.write_text("price = 2")
            self.submit(self.receipt(self.base, "peer-final-" + str(codex), task=self.task))
            event = self.end_turn()
            text = event["systemMessage"] if codex else event["reason"]
            self.assertIn("verify.sh", text)
            self.assertIn(self.task, text)
            if "peer-final" not in text or "independent=pending" in text or (
                    not codex and event["review"]["independent"] != "supplied"):
                missing.append((self.shell, text))
            source.unlink()
        assert not missing, f"workflow-review-9 {missing}"
