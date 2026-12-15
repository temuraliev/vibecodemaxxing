"""Rules that apply even if a command omits every optional risk or UI flag."""
import json
import os
from pathlib import Path
from unittest.mock import patch

from test_progress import HOOKS, ProgressFixture
from turn_state import workflow_key
from stage11_projects import reproduce, seed


class CardFixture(ProgressFixture):
    def begin(self, intent="feature", *options):
        self.env["CODEX_THREAD_ID"] = self.chat
        self.task = self.run_handler([HOOKS / "progress.py", "start", intent, *options])["task"]
        self.subject = self.src / "total.py"
        self.subject.write_text("result = 2")

    def change_card(self, *fields):
        path, = self.home.rglob("*.json")
        db = json.loads(path.read_text())
        row = db["tasks"][self.task]
        for field in fields:
            row.pop(field, None)
        path.write_text(json.dumps(db))

    def record(self, key, *, task=None, code=2, base=None, extra=()):
        before = Path(self.env["VIBECODE_QUALITY_STATE_FILE"]).read_bytes()
        result = self.quality("record", task or self.task, "accepted", "--base", base or self.base,
                              "--review", key, "--evidence", "example", "--corrections", "0",
                              *extra, code=code)
        if code:
            self.assertEqual(Path(self.env["VIBECODE_QUALITY_STATE_FILE"]).read_bytes(), before)
        return result

    def merge_check(self, *flags, code=2, key="peer"):
        return self.check("--base", self.base, "--pre-merge", "--reviewed-head", self.git("rev-parse", "HEAD"),
                          "--independent-review", key, *flags, code=code)


class BoundRequirements(CardFixture):
    def test_explicit_and_legacy_fix_cannot_finish_on_stop(self):
        self.begin("fix")
        self.change_card("regression_required")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.end_turn()
        self.assertFalse(self.mark("status")["full_check"])
        self.mark("check", code=2)
        self.record("peer")
        self.mark("finish", code=2)

    def test_explicit_indirect_ui_survives_transfer(self):
        self.begin("feature", "--ui-impact")
        self.end_turn()
        self.chat = self.env["CODEX_THREAD_ID"] = "next"
        self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
        self.assertTrue(self.mark("status")["ui"])
        self.submit(self.receipt(self.base, "partial", task=self.task))
        self.record("partial")
        self.mark("finish", code=2)
        self.submit(self.captured(self.base, "complete", task=self.task, previous="partial", ui=True))
        self.record("complete")
        self.record("complete", extra=("--owner-approved",), code=0)
        self.assertTrue(self.mark("finish")["accepted"])

    def test_journal_needs_the_same_check_even_for_a_legacy_link(self):
        self.begin()
        self.end_turn()
        self.change_card("journal", "checked_version")
        self.submit(self.receipt(self.base, "ok", task="legacy"))
        self.mark("link-review", "legacy")
        self.record("ok", task="legacy")
        self.record("ok")
        self.mark("check")
        self.record("ok", task="legacy", code=0)
        self.assertTrue(self.mark("status")["accepted"])

    def test_no_acceptance_during_check_or_after_change(self):
        self.begin()
        self.submit(self.receipt(self.base, "ok", task=self.task))
        self.mark("check")

        def overlap(*args, **kwargs):
            self.record("ok")
            return dict(status="passed", checks=[dict(status="passed")], reason="ok")

        with patch("verification.verify", overlap):
            self.mark("check")
        self.subject.write_text("result = 3")
        self.submit(self.receipt(self.base, "new", previous="ok", task=self.task))
        self.record("new")
        self.mark("check")
        self.record("new", code=0)
        self.assertTrue(self.mark("finish")["accepted"])

    def test_wrong_base_does_not_poison_the_first_review(self):
        self.begin()
        other = self.commit()
        self.subject.write_text("result = 3")
        self.mark("check")
        ledger = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
        before = ledger.read_bytes()
        self.assertIn("base", self.submit(self.receipt(other, "wrong", task=self.task), code=2)["error"])
        self.assertEqual(ledger.read_bytes(), before)
        self.record("wrong", base=other)
        self.mark("finish", code=2)
        self.submit(self.receipt(self.base, "right", task=self.task))
        self.record("right", code=0)
        self.assertEqual(self.mark("finish")["step"], "done")

    def test_first_alias_before_stop_or_check_cannot_escape_the_active_task(self):
        self.begin("fix", "--ui-impact")
        self.commit()
        empty = self.quality("report")
        outcome = ("accepted", "--base", self.base, "--corrections", "0", "--evidence", "example")
        self.quality("record", "renamed", *outcome, code=2)
        self.submit(self.receipt(self.base, "alias", task="renamed"), code=2)
        self.assertEqual(self.quality("report"), empty)
        self.merge_check(key="alias")
        self.mark("check", code=2)
        self.submit(self.receipt(self.base, "again", task="renamed"), code=2)
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.assertIn("UI", self.merge_check()["reason"])

    def test_interrupted_first_turn_cannot_hide_behind_another_label(self):
        self.begin("fix", "--ui-impact")
        self.commit()
        self.assertIn("stale", self.ask("Как статус?"))
        empty = self.quality("report")
        self.quality("record", "other", "accepted", "--base", self.base, "--corrections", "0",
                     "--evidence", "example", code=2)
        self.submit(self.receipt(self.base, "alias", task="other"), code=2)
        self.assertEqual(self.quality("report"), empty)
        self.submit(self.receipt(self.base, "peer", task=self.task))
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("UI", self.merge_check()["reason"])

    def two_cards(self, *second):
        self.chat = self.env["CODEX_THREAD_ID"] = "one"
        first = self.run_handler([HOOKS / "progress.py", "start", "feature"])["task"]
        self.chat = "two"
        self.begin(*second)
        self.commit()
        return first, self.task

    def test_conflicting_first_reviews_cannot_select_the_weaker_card(self):
        first, second = self.two_cards("fix", "--ui-impact")
        self.task = first
        self.chat = self.env["CODEX_THREAD_ID"] = "one"
        self.mark("check")
        self.assertIn(second, self.submit(self.receipt(self.base, "weak", task=first), code=2)["error"])
        self.record("weak")
        self.mark("finish", code=2)
        self.submit(self.receipt(self.base, "peer", task=second))
        self.assertEqual(self.quality("report")["reviews"][-1]["requirements"], ["fix", "ui"])
        self.assertIn("UI", self.merge_check()["reason"])

    def test_conflicting_late_check_reaches_the_other_cards_existing_review(self):
        first, second = self.two_cards("feature")
        self.task = first
        self.chat = self.env["CODEX_THREAD_ID"] = "one"
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=first))
        self.task = second
        self.chat = self.env["CODEX_THREAD_ID"] = "two"
        self.mark("check", "--fix", "booking", code=2)
        self.task = first
        self.chat = self.env["CODEX_THREAD_ID"] = "one"
        self.record("peer")
        self.assertFalse(self.mark("status")["full_check"])
        self.mark("finish", code=2)
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("fix", self.merge_check()["reason"])

    def test_interrupted_late_prompt_reaches_the_other_cards_existing_review(self):
        first, _ = self.two_cards("feature")
        self.submit(self.receipt(self.base, "peer", task=first))
        self.assertIn("stale", self.ask("Исправь повторное бронирование"))
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("fix", self.merge_check()["reason"])

    def test_later_card_without_an_edit_does_not_claim_earlier_work(self):
        self.begin()
        self.commit()
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        original = self.task
        self.chat = self.env["CODEX_THREAD_ID"] = "two"
        self.start("Исправь повторное бронирование")
        self.mark("check", "--ui-impact", code=2)
        self.merge_check(code=0)
        self.record("peer", task=original, code=0)

    def test_displaced_before_any_work_does_not_block_a_fresh_task(self):
        self.start("Исправь повторное бронирование")
        previous = self.task
        self.start("Измени расчёт скидки")
        self.assertNotEqual(previous, self.task)
        self.approve_spec("draft")
        (self.src / "display.py").write_text("value = 1")
        self.commit()
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.assertFalse(self.mark("check")["regression_required"])
        self.mark("finish")

    def test_displaced_after_an_edit_still_protects_the_work(self):
        self.begin("fix")
        self.commit()
        original = self.task
        self.start("Измени расчёт скидки")
        self.assertNotEqual(original, self.task)
        self.submit(self.receipt(self.base, "alias", task="other"), code=2)

    def test_review_for_a_new_version_must_start_on_the_original_branch(self):
        self.begin()
        branch = self.git("branch", "--show-current")
        self.git("switch", "-q", "-c", "different")
        self.submit(self.receipt(self.base, "wrong", task=self.task), code=2)
        self.git("switch", "-q", branch)
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.commit()
        fresh = self.receipt(self.base, "fresh", previous="peer", task=self.task)
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.submit(fresh, code=2)
        self.submit(fresh)
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.merge_check(key="fresh", code=0)

    def test_first_legacy_import_keeps_known_rules_while_waiting_for_link(self):
        self.begin("fix")
        self.commit()
        self.end_turn()
        self.change_card("journal", "regression_required")
        self.submit(self.receipt(self.base, "peer", task="legacy"))
        self.record("peer", task="legacy")
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("fix", self.merge_check()["reason"])
        self.mark("link-review", "legacy")

    def test_closed_card_cannot_take_a_new_version(self):
        self.begin()
        self.commit()
        self.mark("check")
        self.submit(self.receipt(self.base, "before", task=self.task))
        self.mark("finish")
        old = self.task
        self.start("Исправь повторное бронирование")
        self.subject.write_text("result = 3")
        self.commit()
        self.submit(self.receipt(self.base, "new", task=old, previous="before"), code=2)
        self.assertEqual([r["id"] for r in self.quality("report")["reviews"]], ["before"])
        self.assertIn("stale", self.merge_check(key="before")["reason"])

    @staticmethod
    def fail_replace(path):
        replace = os.replace

        def inject(source, destination):
            if Path(destination) == path:
                raise OSError("injected replace failure")
            return replace(source, destination)

        return patch("hook_state.os.replace", side_effect=inject)

    def legacy_pair(self):
        self.begin("fix")
        self.commit()
        self.end_turn()
        self.change_card("journal", "regression_required")
        # A previous client did not know which card this review belonged to.
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.submit(self.receipt(self.base, "peer", task="legacy"))
        path, = self.home.rglob("*.json")
        return path, Path(self.env["VIBECODE_QUALITY_STATE_FILE"])

    def test_journal_failure_does_not_commit_a_link_and_retry_works(self):
        card, journal = self.legacy_pair()
        before = card.read_bytes(), journal.read_bytes()
        with self.fail_replace(journal):
            self.assertIn("injected", self.mark("link-review", "legacy", code=2)["reason"])
        self.assertEqual((card.read_bytes(), journal.read_bytes()), before)
        self.assertEqual(self.mark("link-review", "legacy")["review_task"], "legacy")
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("fix", self.merge_check()["reason"])

    def test_card_failure_can_only_strengthen_shared_requirements_before_retry(self):
        card, journal = self.legacy_pair()
        before = card.read_bytes()
        with self.fail_replace(card):
            self.assertIn("injected", self.mark("link-review", "legacy", code=2)["reason"])
        self.assertEqual(card.read_bytes(), before)
        self.assertEqual(json.loads(journal.read_text())["reviews"][-1]["requirements"], ["fix"])
        self.assertEqual(self.mark("link-review", "legacy")["review_task"], "legacy")

    def test_journal_failure_leaves_late_check_retryable(self):
        self.begin()
        self.commit()
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        card, = self.home.rglob("*.json")
        before = card.read_bytes()
        with self.fail_replace(Path(self.env["VIBECODE_QUALITY_STATE_FILE"])):
            self.assertIn("injected", self.mark("check", "--ui-impact", code=2)["reason"])
        self.assertEqual(card.read_bytes(), before)
        self.mark("check", "--ui-impact")
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("UI", self.merge_check()["reason"])

    def test_first_workflow_review_must_originate_in_the_bound_copy(self):
        self.begin("fix")
        self.commit()
        first = self.receipt(self.base, "first", task=self.task)
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.submit(first, code=2)
        self.submit(first)
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.submit(self.receipt(self.base, "again", previous="first", task=self.task))
            self.assertIn("fix", self.merge_check(key="again")["reason"])

    def test_linked_legacy_fix_is_known_before_acceptance_in_another_checkout(self):
        self.begin("fix")
        self.commit()
        self.end_turn()
        self.change_card("journal", "regression_required")
        self.submit(self.receipt(self.base, "peer", task="legacy"))
        self.mark("link-review", "legacy")
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertEqual(self.quality("report")["tasks"], 0)
            self.assertIn("fix", self.merge_check()["reason"])

    def test_late_ui_check_strengthens_the_portable_decision(self):
        self.begin()
        self.commit()
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.mark("check", "--ui-impact")
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("UI", self.merge_check("--owner-approved")["reason"])

    def test_late_fix_on_failed_check_is_also_binding_before_merge(self):
        self.begin()
        self.commit()
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.mark("check", "--fix", "booking", code=2)
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("fix", self.merge_check()["reason"])

    def test_late_prompt_cannot_drop_the_new_rule_outside_the_session(self):
        self.begin()
        self.commit()
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.ask("Исправь повторное бронирование")
        self.assertTrue(self.mark("status")["regression_required"])
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("fix", self.merge_check()["reason"])

    def test_displaced_card_must_be_resumed_before_acceptance(self):
        self.begin()
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.mark("check")
        self.assertIn("spec-read", self.ask("Измени расчёт скидки"))
        self.record("peer")
        self.chat = self.env["CODEX_THREAD_ID"] = "resume"
        self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
        self.record("peer", code=0)

    def test_missing_workflow_cannot_be_accepted_but_can_be_returned(self):
        self.begin()
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.ask("Отмени задачу " + self.task)
        self.record("peer")
        report = self.quality("record", self.task, "returned", "--base", self.base,
                              "--issue", "scope", "--evidence", "example", "--corrections", "1")
        self.assertEqual((report["tasks"], report["accepted"]), (1, 0))

    def test_transfer_from_previous_client_with_a_failed_snapshot(self):
        self.script(self.root / "scripts/verify.sh", "test -f src/valid")
        self.base = self.commit()
        self.begin()
        self.assertIn("failed", str(self.end_turn()))
        self.change_card("retry_version", "ui_impact", "regression_required")
        path, = self.home.rglob("*.json")
        row = json.loads(path.read_text())["tasks"][self.task]
        log = Path(self.env["VIBECODE_TURN_STATE_FILE"])
        turns = json.loads(log.read_text())
        original, = turns
        stable = workflow_key(self.root, self.task)
        self.assertEqual(turns[original]["workflow"], stable)
        turns[original]["workflow"] = workflow_key(self.root, self.task, row["current"])
        unrelated = dict(turns[original], workflow=workflow_key(self.root, "other", row["current"]))
        turns["other"] = unrelated
        log.write_text(json.dumps(turns))
        self.chat = self.env["CODEX_THREAD_ID"] = "next"
        self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
        (self.src / "valid").touch()
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.mark("finish")
        settled = json.loads(log.read_text())
        self.assertNotIn(original, settled)
        self.assertEqual(settled["other"], unrelated)

    def test_availability_of_public_menu_is_distinct_from_access_permissions(self):
        self.start("Восстанови доступность меню при отказе сервера")
        view = self.mark("status")
        self.assertEqual((view["regression_required"], view["ui"], view["high"]), (True, True, False))
        self.start("Измени права доступа к меню")
        self.assertEqual(self.mark("status")["step"], "spec-read")

    def test_merge_requires_known_indirect_screen_even_with_neutral_files(self):
        self.begin("feature", "--ui-impact")
        self.commit()
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.assertIn("UI", self.merge_check("--owner-approved")["reason"])
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("UI", self.merge_check("--owner-approved")["reason"])
        self.submit(self.captured(self.base, "covered", task=self.task, previous="peer", ui=True))
        self.assertIn("owner", self.merge_check(key="covered")["reason"])
        result = self.merge_check("--owner-approved", key="covered", code=0)
        self.assertEqual(result["review"]["ui_evidence"], "supplied")

    def test_second_label_for_the_same_revision_keeps_fix_before_merge_and_acceptance(self):
        self.begin("fix")
        self.commit()
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.submit(self.receipt(self.base, "other", task="renamed"))
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("fix", self.merge_check(key="other")["reason"])
            self.record("other", task="renamed")
        # An independent change with a different target is free to use its own label.
        self.subject.unlink()
        (self.src / "note").write_text("different")
        self.commit()
        self.submit(self.receipt(self.base, "separate", task="separate"))
        self.merge_check(key="separate", code=0)
        self.record("separate", task="separate", code=0)

    def test_second_label_cannot_discard_indirect_screen_or_replace_the_card(self):
        self.begin("feature", "--ui-impact")
        self.commit()
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.submit(self.receipt(self.base, "other", task="other"))
        self.record("other", task="other", extra=("--owner-approved",))
        self.assertIn("UI", self.merge_check("--owner-approved", key="other")["reason"])

    def test_renaming_a_checked_task_cannot_remove_the_need_for_a_bound_receipt(self):
        self.begin()
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.submit(self.receipt(self.base, "other", task="other"))
        self.record("other", task="other")
        self.record("peer", code=0)

    def test_merge_requires_known_fix_even_with_neutral_commit_and_clean_checkout(self):
        source, fixed, test = seed(self, "booking")
        self.start("Исправь повторное бронирование")
        flags, red = reproduce(self, "booking", test)
        path = self.temp / "red.json"
        path.write_text(json.dumps(red))
        source.write_text(fixed)
        self.commit()
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.assertIn("fix", self.merge_check()["reason"])
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            self.assertIn("fix", self.merge_check()["reason"])
            self.assertEqual(self.quality("report")["tasks"], 0)
        proof = [*flags, "--failure-evidence", str(path)]
        self.mark("check", *proof)
        self.record("peer", code=0)
        self.mark("finish")
        # A separate checkout can share the quality journal but not the private session state.
        self.env["HOME"] = str(self.temp / "another")
        self.assertIn("fix", self.merge_check()["reason"])
        self.assertEqual(self.merge_check(*proof, code=0)["regression"]["status"], "passed")

    def test_only_the_local_workflow_can_supply_requirements(self):
        self.begin("fix", "--ui-impact")
        first = self.receipt(self.base, "first", task=self.task)
        self.submit(dict(first, requirements=[]), code=2)
        self.submit(first)
        with patch.dict(self.env, HOME=str(self.temp / "detached")):
            second = self.receipt(self.base, "second", previous="first", task=self.task)
            self.submit(second)
            records = self.quality("report")["reviews"]
            self.assertEqual([r["requirements"] for r in records], [["fix", "ui"]] * 2)
            ledger = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
            state = json.loads(ledger.read_text())
            state["reviews"][-1]["requirements"].remove("fix")
            ledger.write_text(json.dumps(state))
            self.quality("report", code=2)
