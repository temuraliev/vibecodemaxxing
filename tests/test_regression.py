"""The declared repair and the test the normal suite actually ran must agree."""

import json
import shutil
import unittest
from pathlib import Path

from test_harness import ProjectFixture, ROOT

WEB = '<testcase classname="Booking" name="test_web"/>'
RETRY = '<testcase classname="Booking" name="test_retry" file="src/test_booking.py"/>'
FAILURE = '<failure type="AssertionError" message="same-booking"/>'
RED = RETRY.replace("/>", ">" + FAILURE + "</testcase>")


class Contracts(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.verify = self.root / "scripts/verify.sh"
        self.config = self.root / ".vibecode/scenarios.json"
        self.config.parent.mkdir()
        self.case = dict(id="retry", when="Lost reply", expect="Same ID", state="One charge",
                         tests={key: dict(classname="Booking", name=name)
                                for key, name in (("web", "test_web"), ("bot", "test_retry"))})
        self.write_map()
        self.script(self.verify, """if [ -n "$VIBECODE_JUNIT" ]; then
echo '<testsuite>""" + WEB + RETRY + """</testsuite>' > "$VIBECODE_JUNIT"
fi""")
        (self.src / "test_booking.py").write_text("def test_retry(): pass")
        self.base = self.commit()

    def write_map(self):
        flow = {"entries": list(self.case["tests"]), "cases": [self.case]}
        self.config.write_text(json.dumps({"flows": [flow]}))

    def test_removed_test_and_requirement_cannot_disappear_together(self):
        (self.src / "test_booking.py").unlink()
        del self.case["tests"]["bot"]
        self.write_map()
        self.verify.write_text(self.verify.read_text().replace(RETRY, ""))
        head = self.commit()
        self.submit(self.captured(self.base))
        args = ("--pre-merge", "--base", self.base, "--reviewed-head", head,
                "--independent-review", "peer")
        self.assertIn("retry/bot", self.check(*args, code=1)["reason"])
        self.assertIn("retry/bot", self.check("--base", self.base, "--brief")["brief"])
        self.assertEqual(self.check(*args, "--approved-scenario-change", "retry/bot")["status"], "passed")

    def test_deleting_map_requires_each_specific_confirmation(self):
        self.config.unlink()
        self.assertIn("retry/web", self.check(code=1)["reason"])
        one = ("--base", self.base, "--approved-scenario-change", "retry/web")
        self.assertIn("retry/bot", self.check(*one, code=1)["reason"])
        self.assertEqual(self.check(*one, "--approved-scenario-change", "retry/bot")["status"], "passed")

    def test_contract_weakening_is_visible_in_both_stop_formats(self):
        self.case["state"] = "At least one charge"
        self.write_map()
        self.assertIn("retry/web", self.stop()["reason"])
        codex = self.stop(hook_event_name="Stop", session_id="codex")
        self.assertEqual(codex["decision"], "block")
        self.assertIn("retry/bot", codex["reason"])

    def test_reassignment_and_stale_approval(self):
        approval = ("--base", self.base, "--approved-scenario-change", "retry/bot")
        self.assertIn("approval", self.check(*approval, code=2)["reason"])
        self.case["tests"]["bot"]["name"] = "test_other"
        self.write_map()
        self.assertIn("retry/bot", self.check(code=1)["reason"])
        self.assertIn("missing", self.check(*approval, code=1)["reason"])

    def test_reordering_preserves_both_requirements(self):
        self.case["tests"] = dict(reversed(self.case["tests"].items()))
        self.write_map()
        self.assertEqual(self.check()["status"], "passed")

    def test_prior_map_change_is_reviewed_on_full_run_outside_the_turn(self):
        self.config.unlink()
        self.prompt()
        self.prompt(session_id="codex", hook_event_name="UserPromptSubmit")
        (self.src / "main.py").write_text("n = 1")
        self.assertEqual(self.stop()["status"], "passed")
        self.assertIn("[passed]", self.stop(session_id="codex", hook_event_name="Stop")["systemMessage"])
        full = self.check("--base", self.base, code=1)
        self.assertEqual(full["review"]["independent"], "pending")
        self.assertIn("retry/bot", full["reason"])


class LinkedTests(ProjectFixture):
    def test_same_file_lost_one_test_and_legacy_links_need_a_recheck(self):
        self.package("test")
        base = self.commit()
        path = self.src / "test_booking.py"
        web = "def test_web(): pass\n"
        path.write_text(web + "def test_retry(): pass\n")
        for task in ("initial", "returned"):
            self.quality("record", task, "returned", "--base", base, "--corrections", "1",
                         "--evidence", task, "--issue", "double-booking")
        link = ("link", "double-booking", "src/test_booking.py", "--evidence")
        self.quality(*link, "run-1")
        path.write_text(web)
        self.assertEqual(self.quality("report")["lessons"][0]["action"], "revisit test")
        self.assertIn("double-booking", self.check("--brief")["brief"])
        path.write_text(web + "def test_retry(): assert True\n")
        self.assertEqual(self.quality(*link, "run-2")["lessons"][0]["action"], "linked")
        ledger = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
        state = json.loads(ledger.read_text())
        del state["links"]["double-booking"]["sha256"]
        ledger.write_text(json.dumps(state))
        self.assertEqual(self.quality("report")["lessons"][0]["action"], "revisit test")

    def test_command_success_leaves_independent_review_pending(self):
        self.package("test")
        self.commit()
        (self.src / "price.py").write_text("price = 1")
        result = self.check()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["review"]["independent"], "pending")
        self.assertEqual(self.stop()["review"]["independent"], "pending")
        message = self.stop(session_id="codex", hook_event_name="Stop")["systemMessage"]
        self.assertIn("[passed]", message)
        self.assertIn("independent=pending", message)


class Repair(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.verify = self.root / "scripts/verify.sh"
        self.path = self.src / "test_booking.py"
        self.source = self.src / "booking.py"
        self.source.write_text("answer = 'full'")
        self.proof = self.temp / "failure.json"
        self.report(RED + WEB, 1)
        self.base = self.commit()
        self.path.write_text("def test_retry(): assert False, 'same-booking'\ndef test_web(): pass\n")

    def report(self, xml, exit_code=0):
        self.script(self.verify, "echo '<testsuite>" + xml + "</testsuite>' > \"$VIBECODE_JUNIT\"\n"
                    f"exit {exit_code}")

    @property
    def fix(self):
        return ("--base", self.base, "--fix", "lost-reply", "--regression-test",
                self.path.relative_to(self.root).as_posix())

    def capture(self, code=0, pair=("Booking", "test_retry")):
        red = self.check(*self.fix, "--capture-failure", *pair, "--expect", "same-booking", code=code)
        if not code:
            self.assertEqual(red["status"], "reproduced")
            self.proof.write_text(json.dumps(red))
        return red

    def final(self, code=0):
        head = self.commit()
        result = self.check(*self.fix, "--pre-merge", "--reviewed-head", head,
                            "--independent-review", self.peer_review(self.base, head),
                            "--failure-evidence", str(self.proof),
                            code=code)
        if code != 2:
            self.assertEqual(result["review"]["independent"], "supplied")
        return result

    def test_sibling_success_cannot_replace_the_regression_without_a_map(self):
        self.capture()
        self.source.write_text("answer = 'confirmed'")
        self.report(WEB)
        self.assertIn("test_retry (missing)", self.final(1)["reason"])
        self.script(self.verify, "exit 0")
        self.assertIn("JUnit", self.final(1)["reason"])
        self.report(WEB + RETRY)
        result = self.final()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["pre_merge"]["head"], self.git("rev-parse", "HEAD"))
        self.assertEqual(result["regression"]["status"], "passed")

    def test_ordinary_verification_rejects_skipped_duplicated_or_failed_target(self):
        self.capture()
        for xml in (WEB, RETRY.replace("/>", "><skipped/></testcase>"), RETRY * 2, RED):
            with self.subTest(xml=xml):
                self.report(xml)
                r = self.check(*self.fix, "--failure-evidence", str(self.proof), code=1)
                self.assertIn("test_retry", r["reason"])

    def test_map_and_repair_can_share_one_execution(self):
        self.capture()
        config = self.root / ".vibecode/scenarios.json"
        config.parent.mkdir()
        case = dict(id="retry", when="Full", expect="OK", state="Once",
                    tests={"bot": dict(classname="Booking", name="test_retry")})
        config.write_text(json.dumps({"flows": [{"entries": ["bot"], "cases": [case]}]}))
        self.report(WEB + RETRY)
        result = self.final()
        self.assertEqual(result["scenarios"][0]["status"], "passed")
        self.assertEqual(result["regression"]["status"], "passed")
        self.report(WEB)
        self.assertIn("test_retry", self.final(1)["reason"])

    def test_prior_proof_cannot_move_to_another_base_issue_or_weakened_file(self):
        red = self.capture()
        self.report(RETRY)
        self.commit()
        args = (*self.fix, "--failure-evidence", str(self.proof))
        for key in ("base", "fix", "regression_test", "status"):
            bad = {**red, key: "other"}
            self.proof.write_text(json.dumps(bad))
            self.check(*args, code=2)
        self.proof.write_text(json.dumps(red))
        self.path.write_text(self.path.read_text().replace("False", "True"))
        self.assertIn("test", self.final(2)["reason"])

    def test_capture_requires_actual_base_and_only_the_changed_test(self):
        self.source.write_text("answer = 'new'")
        self.assertIn("base", self.capture(2)["reason"])
        self.commit()
        self.assertIn("base", self.capture(2)["reason"])

    def test_ambiguous_test_from_another_file_cannot_cover_the_fix(self):
        self.capture()
        for case in (RETRY.replace(' file="src/test_booking.py"', ""),
                     RETRY.replace('src/test_booking.py', 'src/test_web.py')):
            self.report(case)
            self.assertIn("file", self.final(1)["reason"])

    def test_require_named_failure_on_the_expected_assertion(self):
        for xml, code in ((WEB, 1), (RED, 0), (RED, 2), (RED * 2, 1),
                          (RED.replace("failure", "error"), 1),
                          (RED + "<error/>", 1),
                          (RED + '<testsuite failures="1"/>', 1),
                          (RED.replace(' file="src/test_booking.py"', ""), 1),
                          (RED.replace("same-booking", "same-booking-other"), 1),
                          (RED.replace("AssertionError", "ImportError"), 1),
                          (RED.replace("</testcase>", "<skipped/></testcase>"), 1)):
            with self.subTest(xml=xml, code=code):
                self.report(xml, code)
                self.git("add", "scripts/verify.sh")
                self.git("commit", "--allow-empty", "-qm", "report")
                self.base = self.git("rev-parse", "HEAD")
                self.assertNotEqual(self.capture(2)["status"], "reproduced")

    def test_successful_sibling_suite_and_python_module_identity(self):
        self.report('<testsuite status="passed">' + WEB + '</testsuite>'
                    + RED.replace(' file="src/test_booking.py"', "")
                         .replace('classname="Booking"', 'classname="src.test_booking.Booking"'), 1)
        self.git("add", "scripts/verify.sh")
        self.git("commit", "-qm", "report")
        self.base = self.git("rev-parse", "HEAD")
        self.capture(pair=("src.test_booking.Booking", "test_retry"))

    def prepare_harness(self, web_method="test_retry"):
        self.path.unlink()
        tests = self.root / "tests"
        tests.mkdir()
        self.path = tests / "test_booking.py"
        self.source = tests / "booking.py"
        self.source.write_text("answer = 'full'")
        self.script(self.root / "scripts/test-hooks.sh", "exit 0")
        for name in ("verify.sh", "unittest-report.py"):
            script = ROOT / "scripts" / name
            if script.exists():
                shutil.copy(script, self.root / "scripts")
        (tests / "test_web.py").write_text(
            f"import unittest\nclass Web(unittest.TestCase):\n    def {web_method}(self): pass\n")
        self.base = self.commit()
        self.path.write_text("import unittest, booking\nclass Booking(unittest.TestCase):\n"
                             "    def test_retry(self):\n"
                             "        assert booking.answer == 'confirmed', 'same-booking'\n")

    def test_harness_runner_reports_the_same_python_test_before_and_after(self):
        self.prepare_harness()
        self.capture(pair=("test_booking.Booking", "test_retry"))
        self.source.write_text("answer = 'confirmed'")
        self.assertEqual(self.final()["regression"]["status"], "passed")
        (self.path.parent / "test_web.py").write_text("def retry(): pass\n")
        self.assertEqual(self.check(code=1)["status"], "failed")
        self.assertEqual(self.final(1)["status"], "failed")

    def test_harness_capture_rejects_empty_sibling_file(self):
        self.prepare_harness(web_method="retry")
        result = self.capture(2, pair=("test_booking.Booking", "test_retry"))
        self.assertIn("suite", result["reason"])

    @unittest.skipUnless(shutil.which("node"), "node:test unavailable")
    def test_real_node_retry_after_the_last_seat(self):
        self.path.unlink()
        self.path = self.src / "retry.test.js"
        self.source = self.src / "booking.js"
        self.source.write_text("module.exports = (ids, key) => {if(ids.length) return 'full';"
                               " ids.push(key); return 'confirmed'}\n")
        self.script(self.verify, 'node --test --test-reporter=junit '
                    '--test-reporter-destination="$VIBECODE_JUNIT" src/*.test.js')
        self.base = self.commit()
        self.path.write_text("""
const test = require('node:test'), assert = require('node:assert/strict')
const reserve = require('./booking')
test('src/retry.test.js::retry', () => {
    const ids = []
    assert.equal(reserve(ids, 'bot'), 'confirmed')
    assert.equal(reserve(ids, 'bot'), 'confirmed', 'same-booking')
    assert.deepEqual(ids, ['bot'])
})
""")
        self.capture(pair=("test", "src/retry.test.js::retry"))
        self.assertIn("retry", self.final(1)["reason"])
        self.source.write_text(self.source.read_text().replace(
            "if(ids.length)", "if(ids.includes(key)) return 'confirmed'; if(ids.length)"))
        self.assertEqual(self.final()["regression"]["status"], "passed")
