"""Admission depends on the review's content, scope, and latest recheck."""

import json
from pathlib import Path

from test_harness import ProjectFixture


def problem(status="open", evidence="trace1", severity="blocking"):
    return dict(id="discount", severity=severity, status=status, reason="total", evidence=evidence)


class ReviewEvidence(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.script(self.root / "scripts/verify.sh", "echo tested >> .git/ran")
        self.base = self.commit()
        self.price = self.src / "price.py"
        self.price.write_text("total = 90")
        self.head = self.commit()
        self.ledger = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])

    def merge(self, ref="peer", *, code=0, head=None, more=()):
        return self.check("--pre-merge", "--base", self.base, "--reviewed-head", head or self.head,
                          "--independent-review", ref, *more, code=code)

    def accept(self, ref="peer", *, code=0, task="demo", more=()):
        return self.quality("record", task, "accepted", "--base", self.base, "--corrections", "0",
                            "--evidence", "accepted", "--independent-review", ref, *more, code=code)

    def test_arbitrary_id_and_unrelated_approval_cannot_pass(self):
        self.merge(code=2)
        self.accept(code=2)
        self.assertFalse((self.root / ".git/ran").exists())
        self.submit(self.receipt(self.base))
        self.assertEqual(self.merge()["status"], "passed")
        self.accept(task="other", code=2)
        self.accept()
        self.price.write_text("total = 110")
        self.head = self.commit()
        self.merge(code=2)
        self.accept(code=2)
        wrong_base = self.receipt(self.base, "fresh")
        wrong_base["target"]["base"] = self.head
        self.submit(wrong_base, code=2)

    def test_new_verdict_invalidates_previous_and_blockers_require_explicit_recheck(self):
        self.submit(self.receipt(self.base))
        blocked = self.receipt(self.base, "reject", previous="peer")
        blocked.update(verdict="blocked", findings=[problem()])
        self.submit(blocked)
        for ref in ("peer", "reject"):
            self.merge(ref, code=2)
            self.accept(ref, code=2)
        self.assertIn("discount", self.check("--brief", "--base", self.base)["brief"])
        self.price.write_text("total = 100 - 10")
        self.head = self.commit()
        fresh = self.receipt(self.base, "again", previous="reject")
        old = self.ledger.read_bytes()
        for findings in ([], [problem("fixed")], [problem("open")],
                         [problem("fixed", "new", severity="minor")]):
            self.submit(dict(fresh, findings=findings), code=2)
            self.assertEqual(old, self.ledger.read_bytes())
        fresh.update(findings=[problem("fixed", "rerun2")])
        self.submit(fresh)
        self.assertEqual(self.merge("again")["status"], "passed")
        reopen = self.receipt(self.base, "reopen", previous="again")
        reopen.update(verdict="blocked", findings=[problem("reopened", "trace3")])
        self.submit(reopen)
        self.merge("again", code=2)
        final = self.receipt(self.base, "done", previous="reopen")
        self.submit(dict(final, findings=[problem("fixed", "rerun2")]), code=2)
        final["findings"] = [problem("dismissed", "control4")]
        self.submit(final)
        rows = self.accept("done")["reviews"]
        self.assertEqual([r["id"] for r in rows], ["peer", "reject", "again", "reopen", "done"])
        self.assertEqual(rows[-1]["findings"], final["findings"])

    def test_duplicate_stale_self_review_and_incomplete_verdict(self):
        first = self.receipt(self.base, independent=False)
        self.submit(first)
        self.merge(code=2)
        self.accept(code=2)
        self.submit(first, code=2)
        self.submit(self.receipt(self.base, "next"), code=2)
        row = self.receipt(self.base, "needs-more", previous="peer")
        row.update(verdict="insufficient-evidence", gaps=["unverified"])
        self.submit(row)
        self.merge("needs-more", code=2)
        self.accept("needs-more", code=2)

    def test_related_task_cannot_reset_a_blocker_by_changing_its_label(self):
        first = self.receipt(self.base, "reject")
        first.update(verdict="blocked", findings=[problem()])
        self.submit(first)
        (self.src / "note.md").write_text("related")
        self.head = self.commit()
        self.submit(self.receipt(self.base, "other", task="renamed"))
        self.merge("other", code=2)
        self.accept("other", task="renamed", code=2)
        # A separate change from the same starting point doesn't include the price change.
        self.price.unlink()
        self.head = self.commit()
        self.submit(self.receipt(self.base, "docs", task="manual"))
        self.assertEqual(self.merge("docs")["status"], "passed")

    def test_corrupt_review_chain_fails_closed(self):
        self.submit(self.receipt(self.base))
        data = json.loads(self.ledger.read_text())
        data["reviews"][0]["previous"] = "missing"
        raw = json.dumps(data)
        self.ledger.write_text(raw)
        self.merge(code=2)
        self.accept(code=2)
        self.quality("report", code=2)
        self.assertEqual(self.ledger.read_text(), raw)

    def test_reviewer_reports_minor_improvement_without_blocking(self):
        item = self.receipt(self.base)
        item["findings"] = [problem(severity="minor")]
        self.submit(item)
        self.assertEqual(self.merge()["status"], "passed")

    def test_return_after_approval_requires_fresh_review_and_retains_indirect_ui(self):
        self.submit(self.receipt(self.base))
        flags = ("--base", self.base, "--corrections", "0", "--evidence", "qa")
        self.quality("record", "demo", "returned", *flags, "--issue", "discount")
        self.merge(code=2)
        self.accept(code=2)
        self.submit(self.receipt(self.base, "second", previous="peer"))
        self.quality("record", "demo", "returned", *flags, "--issue", "overflow", "--ui-impact")
        self.merge("second", code=2)
        self.merge("second", code=2, more=("--owner-approved",))
        self.submit(self.receipt(self.base, "again", previous="second"), code=2)
        self.submit(self.captured(self.base, "again", previous="second", ui=True))
        self.merge("again", code=2)
        self.assertEqual(self.merge("again", more=("--owner-approved",))["status"], "passed")

    def test_ui_owner_flag_alone_incomplete_actions_and_stale_screens(self):
        self.head = self.add_page()
        owner = ("--owner-approved",)
        empty = self.receipt(self.base)
        self.submit(empty, code=2)
        self.merge(more=owner, code=2)
        self.accept(more=owner, code=2)
        full = self.captured(self.base, ui=True)
        a, b = full["ui"]
        for edits in [dict(ui=[a]), dict(ui=[a, a]), dict(gaps=["checkout"]),
                      dict(ui=[a, dict(b, observed="missing")]), dict(ui=[a, dict(b, action="remove")]),
                      dict(ui=[a, dict(b, expected="two", observed="two")]),
                      dict(ui=[a, dict(b, shot="../desktop.png")]), dict(ui=[a, dict(b, sha256="0"*64)])]:
            self.submit(dict(full, **edits), code=2)
        (self.materials / a["shot"]).write_bytes(b"not-a-screen")
        self.submit(full, code=2)
        self.submit(self.captured(self.base, ui=True))
        self.merge(code=2)
        self.assertEqual(self.merge(more=owner)["status"], "passed")
        self.accept(code=2)
        self.accept(more=owner)

    def test_ui_claim_and_two_valid_pngs_cannot_prove_a_disabled_action(self):
        self.head = self.add_page()
        self.submit(self.receipt(self.base, ui=True), code=2)
        self.merge(more=("--owner-approved",), code=2)
        self.accept(more=("--owner-approved",), code=2)

    def add_page(self):
        (self.src / "cart.tsx").write_text("export const button = <button disabled>Add</button>")
        return self.commit()

    def test_new_review_while_verifying_invalidates_admission(self):
        self.script(self.root / "scripts/verify.sh", 'echo broken > "$VIBECODE_QUALITY_STATE_FILE"')
        self.head = self.commit()
        self.submit(self.receipt(self.base))
        self.merge(code=2)
