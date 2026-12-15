"""Final review may raise the scope of a workflow's full verification."""
import json
from pathlib import Path
from unittest.mock import patch

from test_progress import ProgressFixture
from test_regression import RED, RETRY


class FullCheckTests(ProgressFixture):
    def begin(self, codex=True):
        self.client(codex)
        self.start("Измени расчёт скидки")
        self.approve_spec("spec")
        (self.src / "price.py").write_text("price = 2")

    def test_indirect_ui_review_requires_full_smoke(self):
        self.package("test", "smoke:ui")
        self.script(self.temp / "npm", 'echo "$*" >> .git/ran')
        self.base = self.commit()
        self.begin()
        self.assertTrue(self.mark("check")["full_check"])
        self.submit(self.captured(self.base, "ui", task=self.task, ui=True))
        acceptance = ("record", self.task, "accepted", "--base", self.base, "--independent-review", "ui",
                      "--corrections", "0", "--evidence", "example", "--owner-approved")
        self.quality(*acceptance, code=2)
        self.assertEqual(self.quality("report")["accepted"], 0)
        self.assertEqual(self.mark("status")["step"], "checks")
        self.mark("finish", code=2)
        self.assertIn("--ui-url", str(self.end_turn()))
        self.assertFalse(self.mark("check", code=2)["full_check"])
        self.assertFalse((self.root / ".git/ran").exists())
        result = self.mark("check", "--ui-url", "http://127.0.0.1:3100")
        self.assertIn("smoke:ui", (self.root / ".git/ran").read_text())
        self.assertEqual(result["step"], "acceptance")
        self.assertFalse(result["accepted"])
        self.assertEqual(self.quality(*acceptance)["accepted"], 1)
        self.assertTrue(self.mark("finish")["accepted"])
        self.assertIn("Задача завершена", str(self.end_turn()))

    def test_indirect_ui_before_first_check(self):
        self.package("smoke:ui")
        self.base = self.commit()
        self.begin(False)
        self.submit(self.captured(self.base, "ui", task=self.task, ui=True))
        self.assertFalse(self.mark("check", code=2)["full_check"])
        self.mark("finish", code=2)

    def test_stop_during_failed_check_cannot_finish(self):
        self.begin()
        self.submit(self.receipt(self.base, "peer", task=self.task))

        def overlap(*args, **kw):
            if kw.get("dirty_only"):
                return dict(status="passed", checks=[dict(status="passed")], reason="passed")
            self.assertIn("Дождаться полной проверки", str(self.end_turn()))
            self.assertFalse(self.mark("status")["full_check"])
            self.mark("finish", code=2)
            return dict(status="failed", checks=[dict(status="failed")], reason="failed")

        with patch("verification.verify", overlap):
            self.assertEqual(self.mark("check", code=1)["step"], "repair")
        self.mark("finish", code=2)
        self.assertEqual(self.mark("check")["step"], "ready")

    def scenario(self):
        config = self.root / ".vibecode/scenarios.json"
        config.parent.mkdir()
        case = dict(id="retry", when="Lost reply", expect="Same ID", state="One charge",
                    tests={"bot": dict(classname="Booking", name="test_retry")})
        config.write_text(json.dumps({"flows": [dict(entries=["bot"], cases=[case])]}))
        self.base = self.commit()
        return config

    def test_scenario_retirement_requires_explicit_scope(self):
        config = self.scenario()
        self.begin()
        config.unlink()
        self.assertIn("retry/bot", self.mark("check", code=1)["reason"])
        self.assertTrue(self.mark("check", "--approved-scenario-change", "retry/bot")["full_check"])
        self.assertIn("уже пройдена", str(self.end_turn()))
        self.assertTrue(self.mark("status")["full_check"])
        (self.src / "price.py").write_text("price = 8")
        # This turn covers only price.py. The new full version still owes the approval.
        self.assertIn("Проверить всю задачу", str(self.end_turn()))
        self.assertFalse(self.mark("status")["full_check"])
        self.assertIn("retry/bot", self.mark("check", code=1)["reason"])

    def test_settled_failure_stays_closed_on_next_prompt(self):
        config = self.scenario()
        for codex in (True, False):
            with self.subTest(codex=codex):
                self.begin(codex)
                config.unlink()
                self.assertIn("retry/bot", str(self.end_turn()))
                self.mark("check", "--approved-scenario-change", "retry/bot")
                self.submit(self.receipt(self.base, "peer-" + str(codex), task=self.task))
                self.assertEqual(self.mark("finish")["step"], "done")
                self.assertIn("Задача завершена", str(self.end_turn()))
                self.ask("Расскажи о проекте")
                self.assertIn("No changes in this turn", str(self.end_turn()))
            self.git("restore", ".vibecode/scenarios.json")
            (self.src / "price.py").unlink()

    def test_slow_full_check_cannot_be_replaced_by_short_stop(self):
        self.begin()
        self.submit(self.receipt(self.base, "slow", task=self.task))

        def needs_time(command, folder, env, remaining):
            return (0, None) if remaining >= 30 else (1, "timed out")

        with patch("verification.run_command", side_effect=needs_time) as run:
            self.assertTrue(self.mark("check")["full_check"])
            self.assertNotIn("timed out", str(self.end_turn()))
            self.assertEqual(self.mark("finish")["step"], "done")
            self.assertIn("Задача завершена", str(self.end_turn()))
            self.assertEqual(run.call_count, 1)

    def test_expired_budget_preserves_failure_but_not_partial_xml(self):
        self.scenario()
        self.begin(False)

        def partial(command, folder, env, remaining):
            Path(env["VIBECODE_JUNIT"]).write_text(xml)
            return None, "timed out"

        with patch("verification.run_command", partial):
            xml = "<testsuite>"
            first = self.end_turn()
            self.assertEqual((first["status"], first["decision"]), ("skipped", "stop"))
            self.assertEqual(first["workflow"]["step"], "checks")
            xml = "<testsuite>" + RED + "</testsuite>"
            second = self.end_turn()
            self.assertEqual(second["status"], "failed")
            self.assertIn("retry/bot", second["reason"])
            self.assertEqual(second["workflow"]["step"], "repair")
            xml = ""
            self.assertEqual(self.end_turn()["workflow"]["step"], "repair")

    def test_failed_or_expired_recheck_does_not_display_past_acceptance_as_current(self):
        self.begin()
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.quality("record", self.task, "accepted", "--base", self.base, "--corrections", "0",
                     "--evidence", "example", "--independent-review", "peer")
        self.assertTrue(self.mark("status")["accepted"])
        with patch("verification.run_command", return_value=(None, "timed out")):
            result = self.mark("check", code=1)
            self.assertTrue(result["timed_out"])
            self.assertEqual(result["step"], "checks")
            self.assertFalse(result["accepted"])
            self.mark("finish", code=2)
        with patch("verification.run_command", return_value=(1, "exit 1")):
            self.assertEqual(self.mark("check", code=1)["step"], "repair")
            self.assertFalse(self.mark("status")["accepted"])
        self.assertTrue(self.mark("check")["accepted"])

    def test_stop_leads_with_the_current_review_gap_in_both_protocols(self):
        for codex in (True, False):
            self.begin(codex)
            self.mark("check")
            previous = None
            for verdict, reason in [("insufficient-evidence", "Проверяющему не хватило"),
                                    ("blocked", "Нужна доработка")]:
                key = verdict + str(codex)
                self.submit(dict(self.receipt(self.base, key, task=self.task, previous=previous),
                                 verdict=verdict))
                event = self.end_turn()
                self.assertTrue(event["systemMessage" if codex else "reason"].startswith(reason), event)
                previous = key
            (self.src / "price.py").write_text("price = 8")
            event = self.end_turn()
            self.assertTrue(event["systemMessage" if codex else "reason"].startswith("Ревью относится"), event)
            (self.src / "price.py").unlink()

    def test_timeout_after_finish_cannot_announce_current_acceptance(self):
        self.recheck_after_finish((None, "timed out"), "checks")

    def test_manual_retry_keeps_confirmed_failure_only_until_the_revision_changes(self):
        self.begin()
        with patch("verification.run_command", return_value=(1, "exit 1")):
            self.assertEqual(self.mark("check", code=1)["step"], "repair")
        with patch("verification.run_command", return_value=(None, "timed out")):
            again = self.mark("check", code=1)
            self.assertTrue(again["timed_out"])
            self.assertEqual(again["step"], "repair")
            (self.src / "price.py").write_text("price = 3")
            self.assertEqual(self.mark("check", code=1)["step"], "checks")
        self.assertTrue(self.mark("check")["full_check"])

    def test_failure_after_finish_cannot_announce_current_acceptance(self):
        self.recheck_after_finish((1, "exit 1"), "repair")

    def recheck_after_finish(self, interruption, expected_step):
        self.begin(False)
        self.submit(self.receipt(self.base, "peer", task=self.task))
        self.end_turn()
        accepted = ("record", self.task, "accepted", "--base", self.base, "--independent-review", "peer",
                    "--corrections", "0", "--evidence", "example")
        self.quality(*accepted)
        archived = self.mark("finish")
        with patch.dict(self.env, VIBECODE_VERIFY_BASE=self.base), patch(
                "verification.run_command", return_value=interruption):
            event = self.end_turn()
        self.assertEqual(event["workflow"]["step"], expected_step)
        self.assertFalse(event["workflow"]["accepted"])
        self.assertFalse(event["workflow"]["full_check"])
        self.assertEqual(self.mark("status"), archived)
        self.quality(*accepted, code=2)

    def test_finish_after_handoff_settles_only_its_failed_turn(self):
        config = self.scenario()
        for codex in (True, False):
            with self.subTest(codex=codex):
                self.client(codex)
                other = "unrelated-" + str(codex)
                self.chat = other
                self.ask("Расскажи о проекте")
                self.begin(codex)
                first = self.chat
                config.unlink()
                self.assertIn("retry/bot", str(self.end_turn()))
                self.chat = other
                self.assertIn("retry/bot", str(self.end_turn()))
                self.chat = "next-" + str(codex)
                self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
                self.mark("check", "--approved-scenario-change", "retry/bot")
                self.submit(self.receipt(self.base, "transfer-" + str(codex), task=self.task))
                self.mark("finish")
                self.assertIn("Задача завершена", str(self.end_turn()))
                self.chat = other
                self.ask("Расскажи о проекте")
                self.assertIn("retry/bot", str(self.end_turn()))
                self.chat = first
                self.ask("Расскажи о проекте")
                self.assertIn("No changes in this turn", str(self.end_turn()))
            self.git("restore", ".vibecode/scenarios.json")
            (self.src / "price.py").unlink()

    def test_saved_result_keeps_antigravity_fields_and_refreshes_review(self):
        self.begin(False)
        self.mark("check")
        for key in ("first", "second"):
            self.submit(self.receipt(self.base, key, task=self.task,
                                     previous="first" if key == "second" else None))
            event = self.end_turn()
            self.assertEqual(event["status"], "passed")
            self.assertEqual(event["source"], "check")
            self.assertEqual(event["root"], str(self.root))
            self.assertEqual(event["checks"][0]["command"], "./scripts/verify.sh")
            self.assertEqual(event["checks"][0]["status"], "passed")
            self.assertEqual(event["review"]["independent"], "supplied")
            self.assertEqual(event["review"]["id"], key)
        self.mark("finish")
        self.assertEqual(self.end_turn()["review"]["id"], "second")

    def test_missing_regression_proof_cannot_be_downgraded(self):
        self.script(self.root / "scripts/verify.sh", f"""
if ! python3 -B src/test_booking.py; then
    echo '<testsuite>{RED}</testsuite>' > "$VIBECODE_JUNIT"
    exit 1
fi
if test -n "$VIBECODE_JUNIT"; then
    echo '<testsuite>{RETRY}</testsuite>' > "$VIBECODE_JUNIT"
fi""")
        self.base = self.commit()
        self.start("Измени расчёт скидки")
        self.approve_spec("spec")
        (self.src / "test_booking.py").write_text(
            "from pathlib import Path\ndef test_retry():\n"
            "    assert Path('src/price.py').is_file(), 'same-booking'\ntest_retry()\n")
        fix = ("--fix", "retry", "--regression-test", "src/test_booking.py")
        red = self.check("--base", self.base, *fix, "--capture-failure", "Booking", "test_retry",
                         "--expect", "same-booking")
        proof = self.temp / "before.json"
        (self.src / "price.py").write_text("price = 2")
        self.submit(self.receipt(self.base, "regression", task=self.task))
        self.mark("check", *fix, "--failure-evidence", str(proof), code=2)
        self.end_turn()
        self.assertFalse(self.mark("status")["full_check"])
        self.mark("finish", code=2)
        self.mark("check", code=2)
        proof.write_text(json.dumps(red))
        self.assertEqual(self.mark("check", *fix, "--failure-evidence", str(proof))["step"], "ready")
        self.assertEqual(self.mark("finish")["step"], "done")

    def test_check_recovers_from_runner_error_and_rejects_misplaced_inputs(self):
        self.begin()
        self.mark("status", "--ui-impact", code=2)
        with patch("verification.verify", side_effect=OSError("cannot read inputs")):
            self.assertEqual(self.mark("check", code=2)["step"], "checks")
        self.assertTrue(self.mark("check")["full_check"])

    def test_full_check_options_and_default_timeout(self):
        self.begin()
        result = dict(status="passed", checks=[dict(status="passed")], reason="passed")
        with patch("verification.verify", return_value=result) as run:
            self.mark("check")
            self.assertEqual(run.call_args.kwargs.get("timeout"), 300)
            self.assertFalse(run.call_args.kwargs.get("approved_removals"))
            self.assertFalse(run.call_args.kwargs.get("approved_scenarios"))
            self.mark("check", "--approved-removal", "old-screen", "--ui-impact", "--timeout", "60")
            fields = run.call_args.kwargs
            self.assertEqual(fields["timeout"], 60)
            self.assertEqual(fields["approved_removals"], ["old-screen"])
            self.assertTrue(fields["ui_impact"])
            self.assertEqual(fields["revision"], self.base)
            self.mark("check", "--fix", "retry", "--regression-test", "tests/test_retry.py",
                      "--failure-evidence", "before.json", "--decision", "docs/decisions/change.json")
            fields = run.call_args.kwargs
            self.assertTrue(fields["ui_impact"])
            self.assertEqual(fields["repair"].base, self.base)
            self.assertEqual(fields["repair"].failure_evidence, "before.json")
            self.assertEqual(fields["decision"], "docs/decisions/change.json")
