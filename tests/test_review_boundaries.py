"""The version being reviewed counts more than a branch name or a placeholder review."""
import json
from unittest.mock import patch

from test_bound_requirements import CardFixture


class BranchRequirements(CardFixture):
    def protected(self):
        before = self.quality("report")
        self.submit(self.receipt(self.base, "alias", task="other"), code=2)
        self.quality("record", "other", "accepted", "--base", self.base, "--corrections", "0",
                     "--evidence", "example", code=2)
        self.assertEqual(self.quality("report"), before)
        self.merge_check(key="alias")

    def test_same_commit_on_new_branch_and_detached_head(self):
        self.begin("fix", "--ui-impact")
        self.commit()
        original = self.git("branch", "--show-current")
        self.git("switch", "-q", "-c", "copy")
        self.protected()
        self.git("switch", "-q", "--detach")
        self.protected()
        self.git("switch", "-q", original)
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.assertIn("UI", self.merge_check()["reason"])

    def test_renaming_a_branch_cannot_clear_a_card(self):
        self.begin("fix")
        self.commit()
        self.git("branch", "-m", "renamed")
        self.protected()

    def test_additional_commit_on_the_same_history(self):
        self.begin("fix")
        self.commit()
        self.git("switch", "-q", "-c", "next")
        (self.src / "note").write_text("extra")
        self.commit()
        self.protected()

    def test_carrying_a_dirty_change_to_a_new_branch_and_a_weaker_card(self):
        self.begin("fix", "--ui-impact")
        stronger = self.task
        self.git("switch", "-q", "-c", "other")
        self.protected()
        self.chat = "two"
        self.begin()
        self.commit()
        self.mark("check")
        self.assertIn(stronger, self.submit(self.receipt(self.base, "weak", task=self.task), code=2)["error"])
        self.record("weak")
        self.merge_check(key="weak")
        self.mark("finish", code=2)

    def test_cross_branch_alias_already_in_the_shared_ledger(self):
        self.begin("fix")
        self.commit()
        self.git("switch", "-q", "-c", "other")
        # A standalone label may have been registered in another checkout.
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.submit(self.receipt(self.base, "alias", task="other"))
        self.record("alias", task="other")
        self.merge_check(key="alias")

    def test_truly_disjoint_branch_can_be_reviewed_and_accepted(self):
        self.begin("fix", "--ui-impact")
        self.commit()
        original = self.git("branch", "--show-current")
        self.git("switch", "-q", "-c", "independent", self.base)
        (self.src / "unrelated.py").write_text("name = 3")
        self.commit()
        # Without seeing the first tree, there is no way to distinguish a
        # separate change from a file carried over while switching branches.
        self.protected()
        self.git("switch", "-q", original)
        self.end_turn()
        self.git("switch", "-q", "independent")
        self.submit(self.receipt(self.base, "different", task="other"))
        self.merge_check(key="different", code=0)
        self.record("different", task="other", code=0)
        self.subject.write_text("result = 2")
        self.commit()
        self.protected()

    def diverge(self, checkpoint, *, carry=True, prior=False):
        self.begin("fix", "--ui-impact")
        (self.src / "note").write_text("only on first branch")
        self.git("add", "src/note")
        self.git("commit", "-qm", "note")
        if prior:
            original = self.subject.read_text()
            self.subject.unlink()
            self.submit(self.receipt(self.base, "earlier", task=self.task))
            self.subject.write_text(original)
        if checkpoint == "stop":
            self.end_turn()
        elif checkpoint == "check":
            self.mark("check", code=2)
        elif checkpoint == "prompt":
            self.assertIn("stale", self.ask("Как статус?"))
        if not carry:
            self.subject.unlink()
        self.git("switch", "-q", "-c", "other", self.base)

    def test_partial_commit_cannot_hide_work_seen_at_stop(self):
        self.diverge("stop")
        self.commit()
        self.protected()

    def test_partial_commit_cannot_hide_the_check_from_a_weaker_card(self):
        self.diverge("check")
        stronger = self.task
        self.chat = "two"
        self.begin()
        (self.src / "extra.py").write_text("value = 1")
        self.commit()
        self.mark("check")
        self.assertIn(stronger, self.submit(self.receipt(self.base, "weak", task=self.task), code=2)["error"])
        self.record("weak")
        self.mark("finish", code=2)

    def test_interruption_after_partial_commit_retains_observed_paths(self):
        self.diverge("prompt")
        self.commit()
        self.protected()

    def test_partial_commit_before_first_observation_needs_reconciliation(self):
        self.diverge(None)
        self.commit()
        self.protected()

    def test_new_work_after_review_still_counts_on_another_branch(self):
        self.diverge("stop", prior=True)
        self.commit()
        self.protected()

    def test_disjoint_work_after_an_observed_partial_commit_is_allowed(self):
        self.diverge("stop", carry=False)
        (self.src / "extra.py").write_text("value = 1")
        self.commit()
        self.submit(self.receipt(self.base, "separate", task="separate"))
        self.merge_check(key="separate", code=0)
        self.record("separate", task="separate", code=0)

    def test_status_before_branch_switch_records_scope_without_advancing_transfer(self):
        self.begin("fix")
        self.commit()
        self.mark("status")
        path, = self.home.rglob("*.json")
        saved = json.loads(path.read_text())["tasks"][self.task]
        self.assertEqual(saved["current"], saved["origin"])
        self.assertEqual(saved["checks"], "pending")
        self.git("switch", "-q", "-c", "separate", self.base)
        (self.src / "extra.py").write_text("value = 1")
        self.commit()
        self.submit(self.receipt(self.base, "other", task="other"))
        self.record("other", task="other", code=0)

    def test_guard_observes_a_transfer_before_running_a_git_command(self):
        self.begin("fix")
        self.commit()
        self.assertFalse(self.bash("git switch -c separate " + self.base))
        self.git("switch", "-q", "-c", "separate", self.base)
        (self.src / "extra.py").write_text("value = 1")
        self.commit()
        self.submit(self.receipt(self.base, "other", task="other"))
        self.merge_check(key="other", code=0)

    def test_observed_paths_accumulate_without_plaintext_between_stops(self):
        self.begin("fix")
        self.commit()
        private = self.src / "private-note.py"
        private.write_text("private_body = 1")
        self.end_turn()
        private.unlink()
        self.end_turn()
        path, = self.home.rglob("*.json")
        for value in ("private-note", "private_body"):
            self.assertNotIn(value, path.read_text())
        self.git("switch", "-q", "-c", "other", self.base)
        private.write_text("private_body = 1")
        self.commit()
        self.protected()

    def test_placeholder_before_any_change_is_not_reviewable(self):
        self.begin("fix")
        self.subject.unlink()
        self.submit(self.receipt(self.base, "unchanged", task=self.task), code=2)
        self.git("commit", "--allow-empty", "-qm", "empty")
        self.submit(self.receipt(self.base, "empty", task=self.task), code=2)
        self.assertEqual(self.quality("report")["reviews"], [])
        self.subject.write_text("result = 2")
        self.commit()
        self.protected()
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.assertIn("fix", self.merge_check()["reason"])

    def test_inherited_dirty_tree_is_not_the_cards_own_change(self):
        unrelated = self.src / "draft.py"
        unrelated.write_text("prior = 1")
        self.begin("fix")
        self.subject.unlink()
        self.submit(self.receipt(self.base, "inherited", task=self.task), code=2)
        unrelated.unlink()
        self.subject.write_text("result = 2")
        self.commit()
        self.protected()

    def test_adding_or_committing_an_inherited_file_preserves_its_contents(self):
        inherited = self.src / "draft.py"
        inherited.write_text("prior = 1")
        self.begin()
        self.subject.unlink()
        self.git("add", "src/draft.py")
        self.submit(self.receipt(self.base, "staged", task=self.task), code=2)
        self.commit()
        self.submit(self.receipt(self.base, "committed", task=self.task), code=2)
        inherited.write_text("prior = 2")
        self.commit()
        self.mark("check")
        self.submit(self.receipt(self.base, "actual", task=self.task))
        self.record("actual", code=0)
        self.mark("finish")

    def test_remaining_inherited_file_after_removing_another_is_not_new_work(self):
        left, right = self.src / "first-draft.py", self.src / "second-draft.py"
        left.write_text("left_draft = 1")
        right.write_text("right_draft = 1")
        self.begin("fix", "--ui-impact")
        self.subject.unlink()
        right.unlink()
        self.submit(self.receipt(self.base, "inherited", task=self.task), code=2)
        self.commit()
        self.submit(self.receipt(self.base, "commit", task=self.task), code=2)
        self.assertFalse(self.quality("report")["reviews"])
        path, = self.home.rglob("*.json")
        for value in ("first-draft", "left_draft", "second-draft", "right_draft"):
            self.assertNotIn(value, path.read_text())
        left.write_text("left_draft = 2")
        self.commit()
        self.submit(self.receipt(self.base, "real", task=self.task))
        self.assertIn("UI", self.merge_check(key="real")["reason"])

    def pre_upgrade(self, inherited=False):
        prior = self.src / "prior.py"
        if inherited:
            prior.write_text("prior = 1")
        self.submit(self.receipt(self.base, "old", task="legacy"))
        self.begin("fix")
        # Simulate the old journal and card on disk, before workflow metadata existed.
        path, = self.home.rglob("*.json")
        db = json.loads(path.read_text())
        db["tasks"][self.task]["journal"] = "legacy"
        path.write_text(json.dumps(db))
        prior.unlink(missing_ok=True)
        self.commit()
        self.protected()

    def test_old_empty_review_does_not_define_independent_files(self):
        self.pre_upgrade()

    def test_old_inherited_review_does_not_define_independent_files(self):
        self.pre_upgrade(inherited=True)
