"""The mutation helper must distinguish a specific failed check from a broken run."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "plugins/vibecode-harness/tools/mutation.py"
PYTHON = """
import unittest
from rule import allow

class Rule(unittest.TestCase):
    def test_limit(self):
        assert not allow(0), "seat-limit"
"""
NODE = """
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {allow} = require('./rule.cjs');
test('limit', () => assert.equal(allow(0), false, 'seat-limit'));
"""


class Mutation(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="mutation tests ")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.rule = self.root / "rule.py"
        self.test = self.root / "test_rule.py"
        self.rule.write_text("def allow(n): return n > 0\n")
        self.test.write_text(PYTHON)
        self.case = "Rule.test_limit"

    def probe(self, status, *, before="n > 0", after="n >= 0", target=None, extra=()):
        code = {"detected": 0, "survived": 1, "inconclusive": 2}[status]
        args = [sys.executable, "-B", TOOL, "--root", self.root,
                "--target", target or self.rule.name, "--replace", before, after,
                "--test", self.test.name, "--case", self.case, "--expect", "seat-limit", *extra]
        result = subprocess.run(args, capture_output=True, text=True, timeout=12,
                                env=dict(os.environ, PRIVATE_FLAG="outside-value"))
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("outside-value", result.stdout + result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["status"], status, data)
        return data

    def test_detected_only_with_two_clean_controls(self):
        self.test.write_text(PYTHON + """
from pathlib import Path
import os
assert 'PRIVATE_FLAG' not in os.environ
assert not Path('NOT_INCLUDED').exists()
assert not Path('run').exists()
Path('run').touch()
""")
        (self.root / "NOT_INCLUDED").touch()
        original = {p.name: p.read_bytes() for p in self.root.iterdir()}
        self.assertEqual(self.probe("detected")["runs"],
                         {"baseline": "passed", "mutant": "assertion", "control": "passed"})
        self.assertEqual(original, {p.name: p.read_bytes() for p in self.root.iterdir()})

    def test_survivor_returns_nonzero(self):
        self.probe("survived", after="n > 1")

    def test_failure_elsewhere_does_not_count(self):
        self.test.write_text(PYTHON.replace('assert not', 'print("seat-limit")\n        assert not')
                             .replace(', "seat-limit"', ', "seat-limit-other"'))
        self.probe("inconclusive")

    def test_wrong_exception_with_correct_message_does_not_count(self):
        self.probe("inconclusive", after="int('seat-limit')")
        self.probe("inconclusive", after="(")

    def test_bad_baseline_or_skip_stops_early(self):
        for command in ('raise AssertionError("seat-limit")', 'self.skipTest("later")'):
            self.test.write_text(PYTHON.replace('assert not allow(0), "seat-limit"', command))
            self.assertEqual(list(self.probe("inconclusive")["runs"]), ["baseline"])

    def test_fixture_failures_are_inconclusive(self):
        for hook in ("setUp", "tearDown"):
            self.test.write_text(PYTHON + f'\n    def {hook}(self):\n        assert not allow(0), "seat-limit"\n')
            self.probe("inconclusive")

    def test_python_assertion_must_come_from_the_selected_test(self):
        self.rule.write_text("def allow(n):\n    assert not (n > 0), 'seat-limit'\n    return False")
        self.probe("inconclusive")
        self.rule.write_text("def allow(n): return n > 0\n" + PYTHON.replace("from rule import allow", ""))
        self.test.write_text(PYTHON + "\nfrom rule import Rule\n")
        self.probe("inconclusive")
        self.test.write_text(PYTHON + "\n    def test_limit(self): assert not allow(0), 'seat-limit'\n")
        self.probe("inconclusive")

    def test_failed_control_cannot_validate_detection(self):
        # A controlled external counter models a flaky test. Never touch the real checkout.
        counter = self.root / "count"
        self.test.write_text(PYTHON + f"""
from pathlib import Path
counter = Path({str(counter)!r})
counter.write_text((counter.read_text() if counter.exists() else '') + 'x')
if len(counter.read_text()) == 3:
    raise RuntimeError('broken control')
""")
        self.assertIn("control", self.probe("inconclusive")["runs"])

    def test_timeout_does_not_count(self):
        data = self.probe("inconclusive", after="__import__('time').sleep(5)",
                          extra=("--timeout", "0.5"))
        self.assertIn("timeout", data["runs"].values())

    def test_preflight_refuses_non_unique_noop_and_unsafe_paths(self):
        self.rule.write_text("def allow(n): return n > 0 or n > 0")
        self.assertFalse(self.probe("inconclusive")["runs"])
        self.rule.write_text("def allow(n): return n > 0")
        (self.root / "indirect.py").symlink_to(self.rule)
        (self.root / ".env").touch()
        for options in (dict(before="absent"), dict(after="n > 0"), dict(target=self.test.name),
                        dict(target=str(self.rule)), dict(target="indirect.py"),
                        dict(extra=("--include", ".env")), dict(extra=("--include", "../rule.py"))):
            with self.subTest(options=options):
                self.assertFalse(self.probe("inconclusive", **options)["runs"])

    def test_exact_case_and_explicit_dependencies(self):
        self.rule.write_text("from config import limit\ndef allow(n): return n > 0")
        (self.root / "config.py").write_text("limit = 0")
        self.probe("inconclusive")
        self.probe("detected", extra=("--include", "config.py"))
        self.case = "Rule.test_lim"
        self.probe("inconclusive", extra=("--include", "config.py"))

    @unittest.skipUnless(shutil.which("node"), "node:test unavailable")
    def test_node_assertion_survivor_and_non_assertion(self):
        self.node_files()
        self.probe("detected")
        self.probe("survived", after="n > 1")
        self.probe("inconclusive", after="JSON.parse('seat-limit')")

    @unittest.skipUnless(shutil.which("node"), "node:test unavailable")
    def test_node_duplicate_skip_and_unrelated_failure(self):
        self.node_files()
        for body in (NODE + "\ntest('limit', () => {});", NODE.replace("test('limit'", "test.skip('limit'"),
                     NODE.replace("=> assert.", "=> (console.log('seat-limit'), assert.")
                         .replace("'seat-limit'));", "'other-rule')));")):
            self.test.write_text(body)
            self.probe("inconclusive")

    @unittest.skipUnless(shutil.which("node"), "node:test unavailable")
    def test_node_assertion_and_declaration_must_belong_to_the_test(self):
        self.node_files()
        self.rule.write_text("const assert = require('node:assert/strict');\n"
                             "exports.allow = n => { assert(!(n > 0), 'seat-limit'); return false }")
        self.probe("inconclusive")
        self.rule.write_text(NODE.replace("const {allow} = require('./rule.cjs');", "const allow = n => n > 0;"))
        self.test.write_text("require('./rule.cjs')")
        self.probe("inconclusive")

    @unittest.skipUnless(shutil.which("node"), "node:test unavailable")
    def test_node_does_not_hide_secondary_fixture_failure(self):
        self.node_files()
        self.test.write_text(NODE + "\nrequire('node:test').afterEach(() => assert(!allow(0), 'other'));")
        self.probe("inconclusive")

    def node_files(self):
        self.case = "limit"
        self.rule = self.root / "rule.cjs"
        self.rule.write_text("exports.allow = n => n > 0")
        self.test = self.root / "test_rule.cjs"
        self.test.write_text(NODE)
