"""Coverage for changed expectations and uncommitted content."""

import json
import shlex
from pathlib import Path

from test_harness import ProjectFixture


class Coverage(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.script(self.root / "scripts/verify.sh", "exit 0")
        self.test = self.src / "test_amount.py"
        self.original = ("def test_discount():\n    assert price(100, 10) == 90\n"
                         "def test_floor():\n    assert price(5, 10) == 0\n")
        self.test.write_text(self.original)
        self.base = self.commit()

    def test_existing_untracked_and_index_bytes_invalidate_review(self):
        local = self.src / "stock.py"
        local.write_text("available = 1")
        receipt = self.receipt(self.base)
        self.submit(receipt)
        args = ("record", "demo", "accepted", "--base", self.base, "--evidence", "ok",
                "--corrections", "0", "--independent-review", "peer")
        self.quality(*args)
        local.write_text("available = 0")
        self.quality(*args, code=2)
        local.write_text("available = 1")
        self.test.write_text("def test_total(): pass")
        self.git("add", "src/test_amount.py")
        self.test.write_text(self.original)
        self.assertNotEqual(self.check("--scope", "--base", self.base)["review_target"], receipt["target"])
        self.quality(*args, code=2)

    def test_self_acceptance_cannot_skip_a_hidden_index_change(self):
        self.test.write_text(self.original.replace("== 90", "> 0"))
        self.git("add", "src/test_amount.py")
        self.test.write_text(self.original)
        self.quality("record", "amount", "accepted", "--base", self.base, "--corrections", "0",
                     "--evidence", "tests", code=2)

    def test_review_each_changed_expectation_even_when_tests_pass(self):
        self.test.write_text(self.original.replace("== 90", "> 0").replace("== 0", ">= 0"))
        head = self.commit()
        current = self.check("--base", self.base)
        self.assertEqual(current["status"], "passed")
        self.assertEqual(len(current["test_changes"]), 2)
        self.assertIn("test_amount.py", self.check("--brief", "--base", self.base)["brief"])
        evidence = self.captured(self.base)
        a,b = evidence["tests"]
        for incomplete in ({}, {a:evidence["tests"][a]}, {**evidence["tests"], b:dict(
                status="verified", caught="same", passed="same")}, {**evidence["tests"], b:dict(
                status="weakened", reason="wrong-total")}):
            self.submit(dict(evidence, tests=incomplete), code=2)
        args = ("record", "demo", "accepted", "--base", self.base, "--evidence", "ok", "--corrections", "0")
        self.quality(*args, code=2)
        self.submit(evidence)
        self.quality(*args, "--independent-review", "peer")
        self.assertEqual(self.check("--pre-merge", "--base", self.base, "--reviewed-head", head,
                                    "--independent-review", "peer")["status"], "passed")

    def test_removed_python_and_skipped_typescript_covered(self):
        page = self.src / "amount.test.ts"
        page.write_text("test('first', () => expect(total).toBe(90))\n"
                        "it('floor', () => expect(value).toBe(0))\n")
        base = self.commit()
        page.write_text(page.read_text().replace("toBe(90)", "toBeTruthy()").replace("it(", "it.skip("))
        self.test.unlink()
        self.assertEqual(len(self.check("--plan", "--base", base)["test_changes"]), 4)
        self.check("--base", base, code=1)

    def test_javascript_expectation_has_a_review_of_its_own(self):
        js = self.src / "cart.spec.js"
        js.write_text("test('discount', () => expect(total).toBe(90))")
        base = self.commit()
        js.write_text("test('discount', () => expect(total).toBeGreaterThan(0))")
        self.assertEqual(self.check("--scope", "--base", base)["test_changes"], ["src/cart.spec.js:1"])

    def test_positive_price_does_not_prove_a_discount_even_with_real_passing_junit(self):
        runner = Path(__file__).resolve().parents[1] / "scripts/unittest-report.py"
        self.script(self.root / "scripts/verify.sh", "set -eu\ncd src\nprintf 'test_amount.py\\0' | python3 -B "
                    + shlex.quote(str(runner)))
        price = self.src / "price.py"
        price.write_text("def price(value, discount): return value - discount")
        exact = ("import unittest\nfrom price import price\nclass Cart(unittest.TestCase):\n"
                 "    def test_discount(self): self.assertEqual(price(100, 10), 90)\n")
        self.test.write_text(exact)
        mapping = self.root / ".vibecode/scenarios.json"
        mapping.parent.mkdir()
        check = {"id": "discount", "when": "100 minus 10", "state": "cart total 90", "expect": "90",
                 "tests": {"cart": {"classname": "test_amount.Cart", "name": "test_discount"}}}
        mapping.write_text(json.dumps({"flows": [{"entries": ["cart"], "cases": [check]}]}))
        base = self.commit()
        self.assertEqual(self.check("--base", base)["status"], "passed")
        price.write_text("def price(value, discount): return value + discount")
        self.check("--base", base, code=1)
        self.test.write_text(exact.replace("assertEqual", "assertGreater").replace(", 90)", ", 0)"))
        head = self.commit()
        result = self.check("--base", base)
        self.assertEqual(result["scenarios"][0]["status"], "passed")
        self.assertEqual(result["review"]["test_review"], "pending")
        self.assertEqual(result["test_changes"], ["src/test_amount.py:4"])
        receipt = self.receipt(base)
        # A pair of different run names without any runs used to be enough.
        self.submit(receipt, code=2)
        receipt["tests"] = {}
        self.submit(receipt, code=2)
        self.check("--pre-merge", "--base", base, "--independent-review", "peer",
                   "--reviewed-head", head, code=2)
        self.quality("record", "demo", "accepted", "--base", base, "--corrections", "0",
                     "--independent-review", "peer", "--evidence", "tests", code=2)
        self.test.write_text(exact)
        self.check("--base", base, code=1)
        price.write_text("def price(value, discount): return max(0, value - discount)")
        self.assertEqual(self.check("--base", base)["status"], "passed")

    def test_skip_remains_visible_on_both_hosts_and_receipt_is_not_a_command(self):
        self.test.write_text(self.original.replace("def test_discount", "@unittest.skip('later')\ndef test_discount"))
        result = self.stop()
        self.assertEqual(result["status"], "passed")
        self.assertTrue(result["test_changes"])
        codex = self.stop(hook_event_name="Stop", session_id="codex")
        self.assertIn("test-review", codex["systemMessage"])
        self.assertFalse(self.quality("report")["reviews"])

    def test_skip_decorator_belongs_to_second_test(self):
        self.test.write_text(self.original.replace("def test_floor", "@unittest.skip('later')\ndef test_floor"))
        changes = self.check("--base", self.base, "--scope")["test_changes"]
        self.assertEqual(changes, ["src/test_amount.py:3"])

    def test_ui_checks_are_pending_even_if_no_project_browser_command(self):
        (self.src / "cart.tsx").write_text("export const button = <button disabled>Add</button>")
        self.assertEqual(self.stop()["review"]["ui_evidence"], "pending")
        self.assertIn("ui=pending", self.stop(hook_event_name="Stop", session_id="ui")["systemMessage"])

    def test_indirect_ui_on_this_snapshot_survives_different_task_labels(self):
        (self.src / "stock.py").write_text("available = 1")
        head = self.commit()
        self.submit(self.receipt(self.base, "plain", task="renamed"))
        self.submit(self.captured(self.base, "screen", ui=True))
        flags = ("--base", self.base, "--corrections", "0", "--evidence", "tests")
        self.quality("record", "another", "accepted", *flags, code=2)
        self.quality("record", "renamed", "accepted", *flags, "--independent-review", "plain",
                     "--owner-approved", code=2)
        merge = ("--pre-merge", "--base", self.base, "--reviewed-head", head, "--independent-review")
        self.check(*merge, "plain", code=2)
        self.check(*merge, "plain", "--owner-approved", code=2)
        self.submit(self.receipt(self.base, "duplicate", task="another"), code=2)
        self.assertEqual(self.check(*merge, "screen", "--owner-approved")["status"], "passed")

    def test_ordinary_verification_does_not_certify_an_edited_source(self):
        self.script(self.root / "scripts/verify.sh", "echo 'value = 0' > src/total.py")
        (self.src / "total.py").write_text("value = 1")
        self.assertIn("changed", self.check("--base", self.base, code=2)["reason"])

    def test_two_different_scopes_cannot_share_the_reviewed_head(self):
        self.test.unlink()
        middle = self.commit()
        (self.src / "total.py").write_text("value = 2")
        head = self.commit()
        self.submit(self.receipt(middle))
        self.check("--pre-merge", "--base", self.base, "--reviewed-head", head,
                   "--independent-review", "peer", code=2)
