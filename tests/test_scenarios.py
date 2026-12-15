"""Scenarios are behavioural requirements, distinct from a successful command."""

import json
import shlex
import sys

from test_harness import ProjectFixture


class EntryPoints(ProjectFixture):
    def test_plan_and_brief_find_real_callers_before_any_project_code_runs(self):
        self.package("test")
        rule = self.src / "booking.py"
        rule.write_text("available = True")
        for name in ("web", "bot", "test_rule"):
            (self.src / (name + ".py")).write_text("from booking import available")
        self.commit()
        plan = self.check("--plan", "--changed", "src/booking.py")
        rule.write_text("available = False")
        brief = self.check("--brief")["brief"]
        for text in ("\n".join(plan["impact"]), brief):
            line = next(s for s in text.splitlines() if "Проверь каждый вход" in s)
            self.assertIn("src/booking.py", line)
            self.assertIn("src/bot.py", line)
            self.assertIn("src/web.py", line)
            self.assertNotIn("test_rule", line)
        self.assertFalse((self.root / "ran").exists())
        self.assertEqual(self.check()["status"], "passed")

    def test_test_imports_alone_do_not_make_a_shared_rule(self):
        self.package("test")
        (self.src / "rule.ts").write_text("export const n = 1")
        for name in ("web", "web.test", "bot.spec"):
            (self.src / (name + ".ts")).write_text("import { n } from './rule'")
        self.assertNotIn("Проверь каждый вход", self.check("--brief")["brief"])
        (self.src / "bot.ts").write_text("import { n } from './rule'")
        self.assertIn("Проверь каждый вход", self.check("--brief")["brief"])


WEB = '<testcase classname="Booking" name="test_web"/>'
BOT = '<testcase classname="Booking" name="test_bot"/>'


class RequiredScenarios(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.verify = self.root / "scripts/verify.sh"
        self.config = self.root / ".vibecode/scenarios.json"
        self.config.parent.mkdir()
        self.case = {
            "id": "sold-out", "when": "Reserve with zero seats left",
            "expect": "Full", "state": "No new reservation",
            "tests": {
                "web": {"classname": "Booking", "name": "test_web"},
                "bot": {"classname": "Booking", "name": "test_bot"},
            },
        }
        self.flow = {"entries": ["web", "bot"], "cases": [self.case]}
        self.write_config()
        self.report(WEB + BOT)
        self.base = self.commit()

    def write_config(self):
        self.config.write_text(json.dumps({"flows": [self.flow]}))

    def report(self, xml):
        self.script(self.verify, "echo run >> .git/ran\n[ -n \"$VIBECODE_JUNIT\" ] || exit 0\n"
                    "cat > \"$VIBECODE_JUNIT\" <<'XML'\n"
                    f"<testsuites><testsuite>{xml}</testsuite></testsuites>\nXML")

    def test_preview_names_required_scenarios_without_running_a_command(self):
        self.case["expect"] = "No seats"
        self.write_config()
        plan = self.check("--plan")
        self.assertIn("independent", plan["review"]["required"])
        self.assertIn("scenarios", plan["review"]["required"])
        self.assertEqual({s["entry"] for s in plan["scenarios"]}, {"web", "bot"})
        brief = self.check("--brief")["brief"]
        self.assertIn("sold-out", brief)
        self.assertIn("test_bot", brief)
        self.assertFalse((self.root / ".git/ran").exists())

    def test_same_test_cannot_stand_in_for_two_channels(self):
        self.case["tests"]["bot"] = self.case["tests"]["web"]
        self.write_config()
        self.assertIn("duplicate", self.check(code=2)["reason"])
        self.assertFalse((self.root / ".git/ran").exists())

    def test_an_entry_without_a_test_is_incomplete(self):
        del self.case["tests"]["bot"]
        self.write_config()
        self.assertIn("bot", self.check("--plan", code=2)["reason"])
        self.assertFalse((self.root / ".git/ran").exists())

    def test_bad_contracts_are_rejected_before_launch(self):
        valid = self.config.read_text()
        for bad in (valid.replace('"state"', '"x"'), valid.replace('"Full"', '""'),
                    valid.replace('"entries":', '"entries": [], "entries":'),
                    '{"flows":[]}', '{"flows":[null]}', '{"run":"echo bypass"}'):
            with self.subTest(bad=bad):
                self.config.write_text(bad)
                self.assertIn("scenarios.json", self.check(code=2)["reason"])
        self.assertFalse((self.root / ".git/ran").exists())

    def test_external_contract_is_not_loaded(self):
        outside = self.temp / "external"
        self.config.rename(outside)
        self.config.symlink_to(outside)
        self.assertIn("scenarios.json", self.check(code=2)["reason"])

    def test_missing_skipped_duplicate_wrong_suite_or_failed_case_cannot_pass(self):
        for other in ("", BOT + BOT, BOT.replace("Booking", "Other"), BOT.replace("bot", "bot2"),
                      BOT.replace("/>", ' status="notrun"/>'),
                      *(BOT.replace("/>", ">" + child + "</testcase>") for child in
                        ("<skipped/>", "<error/>", "<failure/>", "<disabled/>"))):
            with self.subTest(other=other):
                self.report(WEB + other)
                result = self.check(code=1)
                self.assertIn("sold-out", result["reason"])
                self.assertIn("bot", result["reason"])
                self.assertEqual(result["checks"][0]["status"], "passed")

    def test_stale_report_and_parent_environment_cannot_supply_a_new_run(self):
        stale = self.temp / "yesterday.xml"
        stale.write_text(f"<testsuite>{WEB}{BOT}</testsuite>")
        self.env["VIBECODE_JUNIT"] = str(stale)
        self.assertEqual(self.check()["status"], "passed")
        self.assertTrue(stale.read_text().startswith("<testsuite>"))
        self.script(self.verify, 'echo "$VIBECODE_JUNIT" >> .git/path')
        self.assertIn("JUnit", self.check(code=1)["reason"])
        self.assertIn("JUnit", self.check(code=1)["reason"])
        paths = (self.root / ".git/path").read_text().splitlines()
        self.assertEqual(len(set(paths)), 2)
        self.assertNotIn(str(stale), paths)

    def test_invalid_or_linked_reports_do_not_count(self):
        stale = self.temp / "external.xml"
        good = f"<testsuite>{WEB}{BOT}</testsuite>"
        stale.write_text(good)
        for command in ('ln -s ' + shlex.quote(str(stale)) + ' "$VIBECODE_JUNIT"',
                        'echo "<testsuite>" > "$VIBECODE_JUNIT"',
                        "echo '<!DOCTYPE testsuite>" + good + "' > \"$VIBECODE_JUNIT\"",
                        "echo '<log>" + good + "</log>' > \"$VIBECODE_JUNIT\"",
                        "echo '<testsuite><system-out>" + good + "</system-out></testsuite>'"
                        " > \"$VIBECODE_JUNIT\""):
            self.script(self.verify, command)
            self.assertIn("JUnit", self.check(code=1)["reason"])

    def test_real_command_failure_wins_over_passing_report(self):
        self.verify.write_text(self.verify.read_text() + "exit 1\n")
        self.assertEqual(self.check(code=1)["checks"][0]["status"], "failed")

    def test_unrelated_failed_case_cannot_be_hidden_by_a_success_exit(self):
        self.report(WEB + BOT + '<testcase name="other"><failure/></testcase>')
        self.assertIn("JUnit", self.check(code=1)["reason"])

    def test_both_stop_formats_detect_missing_test(self):
        self.report(WEB)
        legacy = self.stop()
        self.assertEqual(legacy["decision"], "continue")
        self.assertIn("bot", legacy["reason"])
        codex = self.stop(session_id="codex", hook_event_name="Stop")
        self.assertEqual(codex["decision"], "block")
        self.assertIn("bot", codex["reason"])

    def test_pre_merge_requires_fresh_results_for_the_configured_tests(self):
        self.report(WEB)
        head = self.commit()
        args = ("--pre-merge", "--base", self.base, "--independent-review")
        self.assertIn("bot", self.check(*args, self.peer_review(self.base, head),
                                        "--reviewed-head", head, code=1)["reason"])
        self.report(BOT + WEB)
        (self.src / "feature.py").touch()
        head = self.commit()
        result = self.check(*args, self.peer_review(self.base, head), "--reviewed-head", head)
        self.assertEqual([s["status"] for s in result["scenarios"]], ["passed", "passed"])
        self.assertFalse(self.git("status", "--porcelain"))

    def test_real_unittest_on_one_channel_misses_a_broken_booking(self):
        # A tiny project runner reports actual assertions in the JUnit subset.
        self.script(self.verify, "cd src\nexec " + shlex.quote(sys.executable) + " -B run.py")
        (self.src / "run.py").write_text("""
import os, unittest
from xml.etree import ElementTree as ET
from test_booking import Booking
suite = ET.Element('testsuite')
class Result(unittest.TextTestResult):
    def addSuccess(self, test):
        super().addSuccess(test)
        ET.SubElement(suite, 'testcase', classname='Booking', name=test.id().split('.')[-1])
result = unittest.TextTestRunner(resultclass=Result).run(
    unittest.defaultTestLoader.loadTestsFromTestCase(Booking))
if os.getenv('VIBECODE_JUNIT'):
    ET.ElementTree(suite).write(os.environ['VIBECODE_JUNIT'])
raise SystemExit(not result.wasSuccessful())
""")
        booking = self.src / "booking.py"
        booking.write_text("def reserve(records):\n    records.append(1)\n    return 'ok'")
        (self.src / "web.py").write_text(
            "from booking import reserve\ndef book(records):\n    return 'full'")
        (self.src / "bot.py").write_text("from booking import reserve as book")
        tests = self.src / "test_booking.py"
        tests.write_text("""
import unittest, web, bot
class Booking(unittest.TestCase):
    def check_full(self, book):
        records = []
        self.assertEqual((book(records), records), ('full', []))
    def test_web(self):
        self.check_full(web.book)
""")
        self.config.unlink()
        # This control models a project that never had required scenarios.
        self.commit()
        self.assertEqual(self.check()["status"], "passed")
        self.write_config()
        self.assertIn("test_bot", self.check(code=1)["reason"])
        tests.write_text(tests.read_text() + "    def test_bot(self):\n        self.check_full(bot.book)\n")
        self.assertIn("AssertionError", self.check(code=1)["reason"])
        booking.write_text("def reserve(records):\n    return 'full'")
        (self.src / "web.py").write_text("from booking import reserve as book")
        self.assertEqual(self.check()["status"], "passed")

    def test_scenario_failure_is_visible_even_when_runner_exits_early(self):
        self.report(WEB + BOT.replace("/>", "><failure/></testcase>"))
        self.verify.write_text(self.verify.read_text() + "exit 1\n")
        result = self.check(code=1)
        self.assertIn("sold-out/bot", result["reason"])
        self.assertIn("exit 1", result["reason"])
        self.assertEqual([s["status"] for s in result["scenarios"]], ["passed", "failed"])

    def test_failed_or_disabled_suite_cannot_claim_success(self):
        for attr in ('errors="1"', 'failures="1"', 'disabled="true"', 'status="skipped"', 'result="failed"'):
            with self.subTest(attr=attr):
                self.report(f"<testsuite {attr}>{WEB}{BOT}</testsuite>")
                self.assertIn("JUnit", self.check(code=1)["reason"])

    def test_automatic_pytest_command_receives_a_private_report_path(self):
        self.verify.unlink()
        (self.root / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
        python = self.root / ".venv/bin/python"
        self.script(python, 'test "$*" = "-m pytest -q --junit-xml=$VIBECODE_JUNIT" || exit 3\n'
                    f"echo '<testsuite>{WEB}{BOT}</testsuite>' > \"$VIBECODE_JUNIT\"")
        plan = self.check("--plan")
        self.assertIn("--junit-xml", plan["checks"][0]["command"])
        self.assertEqual(self.check()["status"], "passed")

    def test_pre_merge_rejects_case_level_skip_flags(self):
        for flag in ('skipped="true"', 'disabled="1"', 'skipped="1"', 'disabled="true"'):
            with self.subTest(flag=flag):
                self.report(WEB + BOT.replace("/>", f" {flag}/>"))
                head = self.commit()
                args = ("--pre-merge", "--base", self.base, "--independent-review",
                        self.peer_review(self.base, head), "--reviewed-head", head)
                self.assertIn("sold-out/bot", self.check(*args, code=1)["reason"])

    def test_aggregate_skips_must_be_accounted_for_in_the_same_suite(self):
        extra = '<testcase classname="Other" name="unrelated"><skipped/></testcase>'
        for counts in ('tests="2" skipped="2"', 'disabled="1"', 'skipped="1"', 'tests="0"'):
            with self.subTest(counts=counts):
                self.report(f"<testsuite {counts}>{WEB}{BOT}</testsuite>{extra}")
                self.assertIn("JUnit", self.check(code=1)["reason"])
        self.report(f'<testsuite tests="3" skipped="1"><testsuite>{WEB}{extra}</testsuite>{BOT}</testsuite>')
        self.assertEqual(self.check()["status"], "passed")

    def test_html_in_captured_output_is_not_an_xml_declaration(self):
        output = "<system-out><![CDATA[<!DOCTYPE html><body>ok</body>]]></system-out>"
        self.report(WEB + BOT.replace("/>", f">{output}</testcase>"))
        self.assertEqual(self.check()["status"], "passed")

    def test_other_failures_reported_by_attributes_still_block(self):
        for flag in ('status="failed"', 'result="failed"', 'status="error"'):
            self.report(WEB + BOT + f'<testcase name="other" {flag}/>')
            self.assertIn("JUnit", self.check(code=1)["reason"])

    def test_pending_browser_is_incomplete_without_any_possible_report(self):
        self.verify.unlink()
        self.package("smoke:ui")
        (self.src / "page.tsx").touch()
        result = self.check(code=2)
        self.assertIn("--ui-url", result["reason"])
        self.assertEqual(result["status"], "skipped")
        self.assertTrue(all(s["status"] == "pending" for s in result["scenarios"]))
        self.assertEqual(self.stop()["status"], "skipped")
        codex = self.stop(hook_event_name="Stop", session_id="codex")
        self.assertIn("[skipped]", codex["systemMessage"])
        self.assertFalse((self.root / "ran").exists())

    def test_skipped_command_cannot_mask_an_existing_report_failure(self):
        self.report(WEB + BOT.replace("/>", "><failure/></testcase>"))
        self.package("smoke:ui")
        (self.src / "page.tsx").touch()
        result = self.check(code=1)
        self.assertIn("sold-out/bot", result["reason"])
        self.assertIn("--ui-url", result["reason"])

    def test_skip_of_a_whole_suite_only_excludes_its_own_cases(self):
        self.report(WEB + BOT + '<testsuite status="skipped"><testcase name="other"/></testsuite>')
        self.assertEqual(self.check()["status"], "passed")
        self.report(WEB + f'<testsuite status="skipped"><testsuite>{BOT}</testsuite></testsuite>')
        self.assertIn("sold-out/bot", self.check(code=1)["reason"])
