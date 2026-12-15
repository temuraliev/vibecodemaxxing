"""Public entry points for the explicit collector and the two admission paths."""

import json
import sys
from pathlib import Path

from test_harness import HOOKS, ProjectFixture

TOOL = HOOKS.parent / "tools/collect.py"


class CollectionFixture(ProjectFixture):
    def collect(self, *, code=0, review="peer", extra=()):
        path = self.temp / "plan.json"
        path.write_text(json.dumps(self.plan))
        return self.invoke([sys.executable, "-IB", TOOL, path, "--task", "demo", "--base", self.base,
                            "--review", review, *extra], code=code)

    def publish(self, capture, *, code=0):
        """The review input contains no results supplied by the test author."""
        note = dict(capture["review"], author="developer", reviewer="peer", verdict="ready",
                    findings=[], gaps=[])
        return self.submit(note, code=code)

    def gates(self, *, code=0, key="peer", owner=False):
        extra = ["--owner-approved"] if owner else []
        args = ["--base", self.base, "--independent-review", key, *extra]
        self.check("--pre-merge", "--reviewed-head", self.head, *args, code=code)
        self.quality("record", "demo", "accepted", "--corrections", "0", "--evidence", "tests",
                     *args, code=code)


class CollectedTests(CollectionFixture):
    def setUp(self):
        super().setUp()
        self.script(self.root / "scripts/verify.sh", "cd src && python3 -B -m unittest")
        self.rule = self.src / "amount.py"
        self.rule.write_text("def price(n, d): return n - d\n")
        self.test = self.src / "test_amount.py"
        self.strict = ("import unittest\nfrom amount import price\nclass Cart(unittest.TestCase):\n"
                       "    def test_discount(self):\n        assert price(100, 10) == 90, 'discount'\n"
                       "    def test_sibling(self):\n        assert price(100, 10) == 90, 'discount'\n")
        self.test.write_text(self.strict)
        self.base = self.commit()
        self.test.write_text(self.strict.replace("100, 10", "120, 30", 1))
        self.head = self.commit()
        self.key = "src/test_amount.py:4"
        self.probe = dict(target="src/amount.py", replace=["n - d", "n + d"], expect="discount")
        self.plan = dict(tests={self.key: self.probe}, ui=[])

    def test_real_controls_auto_attach_and_manifest_is_rechecked(self):
        capture = self.collect()
        manifest = Path(capture["manifest"])
        report = json.loads(manifest.read_text())
        self.assertEqual(report["tests"][self.key]["runs"],
                         dict(baseline="passed", mutant="assertion", control="passed"))
        review = self.publish(capture)["reviews"][-1]
        self.assertEqual(review["tests"][self.key]["status"], "verified")
        self.gates()
        self.assertEqual(self.git("status", "--porcelain"), "")
        manifest.write_text("{}")
        self.gates(code=2)

    def test_weak_assertion_and_borrowed_sibling_are_rejected(self):
        self.test.write_text(self.strict.replace("== 90", "> 0", 1))
        self.head = self.commit()
        self.assertIn("survived", self.collect(code=2)["reason"])
        self.probe["case"] = "Cart.test_sibling"
        self.assertIn("different test", self.collect(code=2)["reason"])
        self.submit(self.receipt(self.base), code=2)
        self.gates(code=2)

    def test_failure_after_success_cannot_reuse_old_collection(self):
        capture = self.collect()
        self.probe["expect"] = "other"
        self.assertIn("inconclusive", self.collect(code=2)["reason"])
        self.publish(capture, code=2)
        self.gates(code=2)

    def test_only_the_collection_the_reviewer_saw_can_be_imported(self):
        first = self.collect()
        self.probe["replace"][1] = "n * d"
        second = self.collect()
        self.assertNotEqual(first["sha256"], second["sha256"])
        self.publish(first, code=2)
        self.gates(code=2)
        self.publish(second)
        self.gates()

    def test_collection_for_other_review_or_revision_is_not_transferable(self):
        capture = self.collect()
        other = dict(capture, review=dict(capture["review"], id="other"))
        self.publish(other, code=2)
        self.rule.write_text("def price(n, d): return n + d\n")
        self.publish(capture, code=2)
        self.submit(self.receipt(self.base), code=2)

    def test_node_test_has_real_negative_and_both_positive_controls(self):
        self.rule = self.src / "calc.cjs"
        self.rule.write_text("exports.calc = (n, d) => n - d;\n")
        js = self.src / "calc.test.cjs"
        js.write_text("const {test} = require('node:test');\nconst assert = require('node:assert/strict');\n"
                      "const {calc} = require('./calc.cjs');\n"
                      "test('total', () => assert.equal(calc(100, 10), 90, 'discount'));\n")
        self.base = self.commit()
        js.write_text(js.read_text().replace("100, 10", "120, 30"))
        self.head = self.commit()
        self.plan["tests"] = {"src/calc.test.cjs:4": dict(self.probe, target="src/calc.cjs")}
        self.publish(self.collect())
        self.gates()

    def test_sibling_on_same_js_line_is_not_evidence_for_weakened_test(self):
        (self.src / "calc.cjs").write_text("exports.calc = (n, d) => n - d;\n")
        js = self.src / "calc.test.cjs"
        js.write_text("const {test} = require('node:test');\nconst assert = require('node:assert/strict');\n"
                      "const {calc} = require('./calc.cjs');\n"
                      "test('sibling', () => assert.equal(calc(120, 30), 90, 'discount')); "
                      "test('total', () => assert.equal(calc(100, 10), 90, 'discount'));\n")
        self.base = self.commit()
        js.write_text(js.read_text().replace("equal(calc(100, 10), 90", "ok(calc(100, 10) > 0"))
        self.head = self.commit()
        self.plan["tests"] = {"src/calc.test.cjs:4": dict(self.probe, target="src/calc.cjs")}
        self.assertIn("ambiguous", self.collect(code=2)["reason"])
        self.gates(code=2)


    def test_legacy_claim_is_readable_but_not_admissible(self):
        capture = self.collect()
        self.publish(capture)
        ledger = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
        state = json.loads(ledger.read_text())
        state.pop("captures")
        state["reviews"][-1].pop("capture_sha256")
        state["reviews"][-1]["tests"][self.key].update(caught="negative", passed="control")
        ledger.write_text(json.dumps(state))
        self.assertEqual(self.quality("report")["reviews"][-1]["verdict"], "ready")
        self.gates(code=2)

    def test_retirement_cannot_excuse_an_existing_weak_test(self):
        receipt = self.receipt(self.base)
        receipt["tests"][self.key] = dict(status="retired", decision="owner", reason="removed")
        self.assertIn("retire", self.submit(receipt, code=2)["error"])

    def test_change_in_shared_helper_cannot_be_charged_to_previous_test(self):
        self.test.write_text(self.strict.split("    def test_sibling")[0] +
                             "class Other(unittest.TestCase):\n"
                             "    def check_amount(self, total):\n        assert total == 90, 'discount'\n"
                             "    def test_total(self):\n        self.check_amount(price(100, 10))\n")
        self.base = self.commit()
        self.test.write_text(self.test.read_text().replace("total == 90", "total > 0"))
        self.head = self.commit()
        self.assertIn("shared", self.collect(code=2)["reason"])
        self.gates(code=2)

    def test_identical_methods_in_two_classes_keep_their_own_identity(self):
        body = ("(unittest.TestCase):\n"
                "    def test_amount(self):\n        assert price(100, 10) == 90, 'discount'\n"
                "    def test_other(self):\n        self.assertTrue(True)\n")
        original = "import unittest\nfrom amount import price\nclass One" + body + "class Two" + body
        self.test.write_text(original)
        self.base = self.commit()
        self.test.write_text(original.replace("== 90", "> 0", 1))
        self.head = self.commit()
        self.assertEqual(self.check("--scope", "--base", self.base)["test_changes"], [self.key])
        self.assertIn("One.test_amount: survived", self.collect(code=2)["reason"])
        self.gates(code=2)

    def test_failed_or_external_plans_are_not_review_evidence(self):
        self.base = self.head
        self.plan["tests"] = {}
        self.plan["ui"] = [dict(screen="login", action="enter", expected="OK",
                                page="/cart", click="#enter", result="#ok")]
        for url in ["https://example.invalid:8000", "http://u@127.0.0.1:8000", "file:///tmp"]:
            self.assertIn("loopback", self.collect(code=2, extra=("--ui-url", url))["reason"])
        self.assertIn("trusted plan", self.invoke([sys.executable, "-IB", TOOL, self.test,
                            "--base", self.base, "--review", "peer", "--task", "demo"], code=2)["reason"])
