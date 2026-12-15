"""Reproduce the loss of original obligations between two public hook sessions."""
from test_progress import ProgressFixture


class FixTransfer(ProgressFixture):
    def test_fix_must_keep_evidence_and_indirect_ui(self):
        regressions = []
        for codex in (True, False):
            self.client(codex)
            self.start("Исправь ошибку цены на экране корзины")
            self.approve_spec("spec")
            source = self.src / "total.py"
            source.write_text("result = 90")
            self.end_turn()
            self.chat = "continued"
            self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
            self.submit(self.receipt(self.base, "review-" + str(codex), task=self.task))
            view = self.mark("status")
            if view["full_check"] or not view.get("ui") or "--fix" not in view["next_action"]:
                regressions.append((self.shell, view["step"], view["full_check"], view.get("ui")))
            else:
                self.mark("check", code=2)
                self.mark("finish", code=2)
            source.unlink()
        assert not regressions, f"fix-transfer-requirements {regressions}"
