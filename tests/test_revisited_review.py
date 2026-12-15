"""A restored snapshot can acquire stricter requirements after a valid early review."""
import json
from pathlib import Path
from unittest.mock import patch

from stage11_projects import reproduce, seed
from test_bound_requirements import CardFixture


class RevisitedReview(CardFixture):
    def reviewed(self, *, commit=False):
        self.task = "start"
        self.task = self.old = self.mark("feature")["task"]
        self.subject = self.src / "total.py"
        self.subject.write_text("result = 2")
        if commit:
            self.head = self.commit()
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.assertEqual(self.mark("status")["step"], "ready")

    def stronger(self):
        self.chat, self.task = "two", "start"
        self.task = self.mark("fix", "--ui-impact")["task"]

    def rewind(self):
        self.reviewed()
        self.subject.unlink()
        self.stronger()
        self.subject.write_text("result = 2")

    def earlier(self):
        self.chat, self.task = "one", self.old

    def test_finish_checks_for_a_conflict_before_either_turn_ends(self):
        self.rewind()
        self.earlier()
        self.record("peer")
        self.mark("finish", code=2)
        self.assertNotIn(self.mark("status")["step"], ("ready", "accepted", "done"))

    def test_status_and_stop_cannot_announce_readiness_over_a_conflict(self):
        self.rewind()
        stronger = self.task
        self.earlier()
        status = self.mark("status")
        self.assertEqual(status["step"], "blocked")
        self.assertEqual(status["conflicting_task"], stronger)
        self.assertIn(stronger, status["next_action"])
        self.assertNotIn("Можно завершить техническую задачу", str(self.end_turn()))
        self.assertNotIn('"step": "ready"', self.ask("Как статус?"))
        self.mark("finish", code=2)

    def test_observation_invalidates_earlier_acceptance_of_restored_work(self):
        self.reviewed()
        self.record("peer", code=0)
        self.subject.unlink()
        self.stronger()
        self.subject.write_text("result = 2")
        self.mark("status")
        self.earlier()
        view = self.mark("status")
        self.assertFalse(view["accepted"] or view["full_check"])
        self.assertTrue(view["ui"] and view["regression_required"])
        self.mark("finish", code=2)

    def test_failed_observation_does_not_commit_a_checkpoint_and_can_be_retried(self):
        self.rewind()
        card, = self.home.rglob("*.json")
        journal = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
        before = card.read_bytes(), journal.read_bytes()
        with patch("hook_state.os.replace", side_effect=OSError("write failed")) as save:
            self.assertIn("write failed", self.mark("status", code=2)["reason"])
            self.assertEqual(save.call_args.args[1], journal)
        self.assertEqual((card.read_bytes(), journal.read_bytes()), before)
        self.mark("status")
        self.assertEqual(self.quality("report")["reviews"][-1]["requirements"], ["fix", "ui"])
        self.earlier()
        self.mark("finish", code=2)

    def replay_commit(self, action):
        self.reviewed(commit=True)
        first = self.git("branch", "--show-current")
        self.git("switch", "-q", "-c", "second", self.base)
        self.stronger()
        self.git("merge", "-q", "--ff-only", self.head)
        if action == "stop":
            self.end_turn()
        elif action == "status":
            self.mark("status")
        elif action == "guard":
            self.assertFalse(self.bash("git switch " + first))
        elif action == "prompt":
            self.assertIn("stale", self.ask("Как статус?"))
        self.git("switch", "-q", first)
        self.earlier()
        # A separate checkout only sees the shared journal.
        with patch.dict(self.env, HOME=str(self.temp / "clean")):
            self.assertIn("UI", self.merge_check()["reason"])
        self.assertEqual(self.quality("report")["reviews"][-1]["requirements"], ["fix", "ui"])
        self.assertFalse(self.mark("status")["full_check"])
        self.record("peer")
        self.mark("finish", code=2)

    def test_status_preserves_restored_commit_in_another_checkout(self):
        self.replay_commit("status")

    def test_stop_preserves_restored_commit_in_another_checkout(self):
        self.client(False)
        self.replay_commit("stop")

    def test_tool_guard_preserves_restored_commit_in_another_checkout(self):
        self.replay_commit("guard")

    def test_read_only_prompt_preserves_restored_commit_in_another_checkout(self):
        self.client(False)
        self.replay_commit("prompt")

    def restore_earlier_review(self, *, alias=False, stop=False):
        self.reviewed(commit=True)
        first = self.git("branch", "--show-current")
        extra = self.src / "extra.py"
        # Two more reviews at the same HEAD, each with a different snapshot.
        prior = "peer"
        for key in ("second", "third"):
            extra.write_text("value = " + repr(key))
            self.submit(self.receipt(self.base, key, task=self.task, previous=prior))
            prior = key
        extra.unlink()
        history = self.quality("report")["reviews"]
        self.git("switch", "-q", "-c", "restored", self.base)
        self.stronger()
        self.git("merge", "-q", "--ff-only", self.head)
        if stop:
            self.end_turn()
        else:
            self.mark("status")
        self.git("switch", "-q", first)
        self.earlier()
        name, previous = ("other", None) if alias else (self.old, prior)
        with patch.dict(self.env, HOME=str(self.temp / "clean")):
            self.submit(self.receipt(self.base, "recheck", task=name, previous=previous))
            self.assertIn("UI", self.merge_check(key="recheck")["reason"])
            rows = self.quality("report")["reviews"]
            self.assertEqual(len(rows), len(history) + 1)
            for entry in rows:
                self.assertEqual(entry["requirements"], ["fix", "ui"])
            for original, current in zip(history, rows[:-1], strict=True):
                self.assertEqual(dict(original, requirements=current["requirements"]), current)
        self.mark("finish", code=2)

    def test_restoring_a_superseded_review_protects_the_whole_follow_up_chain(self):
        self.restore_earlier_review()

    def test_superseded_review_cannot_be_restored_by_changing_its_label(self):
        self.client(False)
        self.restore_earlier_review(alias=True, stop=True)

    def review_successors(self, *, shared=False, high=False):
        self.reviewed(commit=True)
        branch = self.git("branch", "--show-current")
        (self.src / "extra.py").write_text("value = 1")
        second = self.commit()
        self.submit(self.receipt(self.base, "second", task=self.task, previous="peer"))
        if shared:
            branch = "linked"
            self.git("switch", "-q", "-c", branch, self.base)
            self.chat, self.task = "three", "start"
            self.task = self.mark("feature")["task"]
            self.git("merge", "-q", "--ff-only", second)
            self.submit(self.receipt(self.base, "linked", task=self.task))
            (self.src / "more.py").write_text("value = 2")
            self.commit()
            self.submit(self.receipt(self.base, "third", task=self.task, previous="linked"))
        self.git("switch", "-q", "-c", "restored", self.base)
        self.chat, self.task = "two", "start"
        if high:
            self.task = self.mark("fix", "--high-risk")["task"]
            self.approve_spec("draft")
        else:
            self.task = self.mark("fix")["task"]
        self.git("merge", "-q", "--ff-only", self.head)
        return branch

    def test_import_of_a_stricter_review_protects_successors_before_status_or_stop(self):
        branch = self.review_successors()
        journal = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
        before = journal.read_bytes()
        review = self.receipt(self.base, "other", task=self.task)
        self.submit(dict(review, previous="wrong"), code=2)
        self.assertEqual(journal.read_bytes(), before)
        with patch("hook_state.os.replace", side_effect=OSError("write failed")) as save:
            self.assertIn("write failed", self.submit(review, code=2)["error"])
            self.assertEqual(save.call_args.args[1], journal)
        self.assertEqual(journal.read_bytes(), before)
        self.submit(review)
        with patch.dict(self.env, HOME=str(self.temp / "clean")):
            self.git("switch", "-q", branch)
            denied = self.merge_check(key="second")
            self.assertIn("fix", denied["reason"])
            self.assertIn("regression", denied["review"]["required"])
            rows = self.quality("report")["reviews"]
            self.assertEqual([r["requirements"] for r in rows], [["fix"]] * 3)
            for old, new in zip(json.loads(before)["reviews"], rows[:-1], strict=True):
                self.assertEqual(dict(old, requirements=["fix"]), new)

    def test_successor_shared_by_two_tasks_carries_new_rules_through_both(self):
        self.client(False)
        branch = self.review_successors(shared=True)
        self.submit(self.receipt(self.base, "other", task=self.task))
        with patch.dict(self.env, HOME=str(self.temp / "clean")):
            self.git("switch", "-q", branch)
            self.assertIn("fix", self.merge_check(key="third")["reason"])

    def test_observation_also_protects_a_successor_under_another_task(self):
        branch = self.review_successors(shared=True)
        self.mark("status")
        with patch.dict(self.env, HOME=str(self.temp / "clean")):
            self.git("switch", "-q", branch)
            self.assertIn("fix", self.merge_check(key="third")["reason"])

    def test_stricter_import_combines_risk_and_screen_without_changing_review_evidence(self):
        branch = self.review_successors(high=True)
        self.submit(self.captured(self.base, "other", task=self.task, ui=True))
        with patch.dict(self.env, HOME=str(self.temp / "clean")):
            self.git("switch", "-q", branch)
            denied = self.merge_check("--owner-approved", key="second")
            self.assertIn("UI", denied["reason"])
            self.assertEqual(denied["review"]["risk"], "high")
            self.assertTrue(denied["review"]["ui"])
            self.assertEqual(denied["review"]["ui_evidence"], "pending")
            self.assertTrue({"independent", "visual", "verify-ui", "regression"}
                            <= set(denied["review"]["required"]))
            first, second, current = self.quality("report")["reviews"]
            for entry in first, second, current:
                self.assertEqual(entry["requirements"], ["fix", "high", "ui"])
            self.assertFalse(first["ui_required"] or second["ui_required"])
            self.assertTrue(current["ui_required"])

    def test_strengthening_a_later_snapshot_preserves_unrelated_earlier_history(self):
        self.reviewed(commit=True)
        first = self.git("branch", "--show-current")
        original, = self.quality("report")["reviews"]
        extra = self.src / "extra.py"
        extra.write_text("value = 1")
        self.submit(self.receipt(self.base, "second", task=self.task, previous="peer"))
        extra.unlink()
        self.git("switch", "-q", "-c", "restored", self.base)
        self.stronger()
        self.git("merge", "-q", "--ff-only", self.head)
        extra.write_text("value = 1")
        self.mark("status")
        before, later = self.quality("report")["reviews"]
        self.assertEqual(before, original)
        self.assertEqual(later["requirements"], ["fix", "ui"])
        extra.unlink()
        self.git("switch", "-q", first)
        self.earlier()
        self.mark("finish", code=2)

    def test_restored_version_can_finish_after_proving_the_new_requirement(self):
        source, fixed, test = seed(self, "booking")
        self.task = "start"
        self.old = self.task = self.mark("feature")["task"]
        flags, red = reproduce(self, "booking", test)
        proof = self.temp / "failure.json"
        proof.write_text(json.dumps(red))
        source.write_text(fixed)
        head = self.commit()
        first = self.git("branch", "--show-current")
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.assertEqual(self.mark("status")["step"], "ready")
        self.git("switch", "-q", "-c", "second", self.base)
        self.chat, self.task = "two", "start"
        self.task = self.mark("fix")["task"]
        self.git("merge", "-q", "--ff-only", head)
        self.mark("status")
        self.git("switch", "-q", first)
        self.earlier()
        self.assertEqual(self.mark("status")["step"], "checks")
        self.mark("finish", code=2)
        verified = self.mark("check", *flags, "--failure-evidence", str(proof))
        self.assertEqual(verified["step"], "ready")
        self.record("peer", code=0)
        self.assertTrue(self.mark("finish")["accepted"])

    def test_card_started_at_the_same_commit_without_changes_does_not_claim_it(self):
        self.reviewed(commit=True)
        self.stronger()
        self.mark("status")
        self.end_turn()
        self.earlier()
        self.merge_check(code=0)
        self.record("peer", code=0)
        self.assertTrue(self.mark("finish")["accepted"])

    def test_stop_with_a_previous_client_archive_can_report_the_last_check(self):
        self.client(False)
        self.reviewed(commit=True)
        self.mark("finish")
        path, = self.home.rglob("*.json")
        original = json.loads(path.read_text())
        archive = original["tasks"][self.task]["closed"]
        archive.pop("regression_required")
        path.write_text(json.dumps(original))
        event = self.end_turn()
        self.assertEqual(event["workflow"]["step"], "done")
        self.assertEqual(self.mark("status"), archive)

    def test_unrelated_prior_review_still_allows_the_first_task_to_finish(self):
        self.reviewed(commit=True)
        first = self.git("branch", "--show-current")
        self.git("switch", "-q", "-c", "second", self.base)
        self.stronger()
        (self.src / "different.py").write_text("value = 1")
        self.commit()
        self.submit(self.receipt(self.base, "separate", task=self.task))
        self.git("switch", "-q", first)
        self.earlier()
        self.merge_check(code=0)
        self.record("peer", code=0)
        self.assertTrue(self.mark("finish")["accepted"])


class StandaloneReview(CardFixture):
    """A trusted observation is meaningful even if the earlier work had no card."""

    def ordinary_changes(self, *, independent=True):
        self.branch = self.git("branch", "--show-current")
        (self.src / "one.py").write_text("value = 1")
        self.first = self.commit()
        self.submit(self.receipt(self.base, "first", task="ordinary", independent=independent))
        (self.src / "two.py").write_text("value = 2")
        self.second = self.commit()
        self.submit(self.receipt(self.base, "second", task="ordinary", previous="first",
                                 independent=independent))
        self.history = self.quality("report")["reviews"]

    def discover_screen(self, head):
        self.git("switch", "-q", "-c", "extra", head)
        self.submit(self.captured(self.base, "visual", task="details", ui=True))

    def test_ui_discovered_without_a_card_applies_to_the_next_review(self):
        self.ordinary_changes()
        self.discover_screen(self.first)
        self.assertIn("owner", self.merge_check(key="visual")["reason"])
        self.merge_check("--owner-approved", key="visual", code=0)
        self.record("visual", task="details", extra=("--owner-approved",), code=0)
        self.git("switch", "-q", self.branch)
        self.assertIn("UI", self.merge_check("--owner-approved", key="second")["reason"])
        self.record("second", task="ordinary", extra=("--owner-approved",))
        self.assertEqual(self.quality("report")["reviews"][:2], self.history)
        (self.src / "three.py").write_text("value = 3")
        self.commit()
        self.submit(self.receipt(self.base, "third", task="ordinary", previous="second"), code=2)
        self.submit(self.captured(self.base, "third", task="ordinary", previous="second", ui=True))
        self.record("third", task="ordinary")
        self.record("third", task="ordinary", extra=("--owner-approved",), code=0)
        self.merge_check("--owner-approved", key="third", code=0)

    def test_a_standalone_capture_reaches_the_successor_of_a_shared_card(self):
        self.client(False)
        self.ordinary_changes()
        self.git("switch", "-q", "-c", "linked", self.base)
        self.task = "start"
        self.task = self.mark("feature")["task"]
        self.git("merge", "-q", "--ff-only", self.second)
        self.submit(self.receipt(self.base, "linked", task=self.task))
        (self.src / "three.py").write_text("value = 3")
        self.commit()
        self.mark("check")
        self.submit(self.receipt(self.base, "third", task=self.task, previous="linked"))
        self.assertEqual(self.mark("status")["step"], "ready")
        with patch.dict(self.env, HOME=str(self.temp / "clean")):
            self.discover_screen(self.first)
            self.git("switch", "-q", "linked")
            self.assertIn("UI", self.merge_check(key="third")["reason"])
        self.assertTrue(self.mark("status")["ui"])
        self.mark("finish", code=2)

    def test_only_the_shared_version_and_its_successors_need_proof(self):
        self.ordinary_changes()
        self.discover_screen(self.second)
        self.git("switch", "-q", "-c", "earlier", self.first)
        self.submit(self.receipt(self.base, "separate", task="separate"))
        self.merge_check(key="separate", code=0)
        self.record("separate", task="separate", code=0)

    def test_incomplete_capture_target_blocks_review_without_overwriting_the_ledger(self):
        self.ordinary_changes()
        self.discover_screen(self.second)
        path = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
        state = json.loads(path.read_text())
        del state["captures"]["details"]["target"]["base"]
        path.write_text(json.dumps(state))
        raw = path.read_bytes()
        self.quality("report", code=2)
        self.assertIn("target", self.merge_check("--owner-approved", key="visual")["reason"])
        self.assertEqual(path.read_bytes(), raw)

    def test_a_recorded_high_risk_decision_cannot_be_replaced_by_a_self_review(self):
        self.ordinary_changes(independent=False)
        self.git("switch", "-q", "-c", "extra", self.first)
        self.submit(self.receipt(self.base, "strict", task="details"))
        self.quality("record", "details", "accepted", "--base", self.base, "--high-risk",
                     "--independent-review", "strict", "--corrections", "0", "--evidence", "example")
        self.submit(self.receipt(self.base, "self", task="alias", independent=False))
        self.record("self", task="alias")
        self.git("switch", "-q", self.branch)
        self.record("second", task="ordinary")
        self.submit(self.receipt(self.base, "new", task="ordinary", previous="second"))
        self.quality("record", "ordinary", "accepted", "--base", self.base, "--independent-review", "new",
                     "--corrections", "0", "--evidence", "example")
