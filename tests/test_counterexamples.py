"""Run trusted probes on disposable sources, independently of any project suite."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent
TOOL = HERE.parent / "plugins/vibecode-harness/tools/counterexamples.py"


class Search(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="vibe histories ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "example_booking.py"
        self.checker = self.root / "example_booking_check.py"
        for path in (self.source, self.checker):
            shutil.copyfile(HERE / path.name, path)
        self.actions = ("--action", "web-A", "--action", "bot-A", "--action", "bot-B")

    def search(self, verdict, *args):
        env = dict(os.environ, PRIVATE_FLAG="not-for-projects")
        r = subprocess.run([sys.executable, "-B", TOOL, "--root", self.root,
                            "--target", self.source.name, "--oracle", self.checker.name, *args],
                           timeout=12, capture_output=True, text=True, env=env)
        self.assertNotIn("not-for-projects", r.stdout + r.stderr)
        self.assertEqual(r.returncode, {"clear": 0, "counterexample": 1, "inconclusive": 2}[verdict],
                         r.stdout + r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["status"], verdict, data)
        return data

    def test_shortest_cross_channel_retry_on_real_code_then_fix(self):
        original = self.source.read_text()
        # A premature availability check on the bot path rejects a legitimate retry.
        defect = original.replace("def bot(self, client, key):",
                                  "def bot(self, client, key):\n        if self.remaining == 0: return None")
        self.source.write_text(defect)
        result = self.search("counterexample", *self.actions, "--depth", "2")
        self.assertEqual(result["steps"], ["web-A", "bot-A"])
        self.assertTrue(result["reproduced"])
        self.assertEqual(result["examined"], 5)
        replay = self.search("counterexample", "--replay", json.dumps(result["steps"]))
        self.assertEqual(replay["inputs_sha256"], result["inputs_sha256"])
        self.assertEqual(self.source.read_text(), defect)
        self.source.write_text(original)
        self.assertEqual(self.search("clear", *self.actions, "--depth", "2")["examined"], 12)

    def test_refusal_on_first_action_and_lost_reply_after_another_customer(self):
        source = self.source.read_text()
        self.source.write_text(source.replace("self.remaining == 0", "True"))
        self.assertEqual(self.search("counterexample", *self.actions)["steps"], ["web-A"])
        defect = source.replace("if self.remaining == 0:\n",
                                "if self.remaining == 0:\n                self.refused = True\n")
        self.source.write_text(defect.replace("if request in self.bookings:\n",
                               "if request in self.bookings:\n                if getattr(self, 'refused', False): return None\n"))
        r = self.search("counterexample", "--action", "web-A", "--action", "bot-B", "--depth", "3")
        self.assertEqual(r["steps"], ["web-A", "bot-B", "web-A"])
        self.assertTrue(r["reproduced"])

    def test_timeout_cannot_complete_a_search(self):
        self.checker.write_text("import time\ndef check(module, steps): time.sleep(2)")
        data = self.search("inconclusive", "--action", "slow", "--timeout", "0.1")
        self.assertIn("timeout", data["reason"])

    def test_booking_example_rejects_an_invalid_initial_state(self):
        self.source.write_text(self.source.read_text().replace("self.charges = []", "self.charges = ['A']"))
        result = self.search("inconclusive", *self.actions)
        self.assertIn("empty", result["reason"])
        self.assertEqual(result["examined"], 0)

    def test_booking_number_must_be_an_integer_not_a_confirmation_flag(self):
        self.source.write_text(self.source.read_text().replace("return self.bookings[request]", "return True"))
        result = self.search("counterexample", *self.actions)
        self.assertEqual(result["steps"], ["web-A"])

    def test_numeric_neighbours_and_copy_isolation(self):
        self.checker.write_text("""
import os
from pathlib import Path
assert "PRIVATE_FLAG" not in os.environ
assert not Path("leftover").exists()
Path("leftover").touch()
def check(module, steps):
    return not steps or steps[0] != 4
""")
        result = self.search("counterexample", "--boundary", "5", "--depth", "1")
        self.assertEqual(result["steps"], [4])
        self.assertFalse((self.root / "leftover").exists())

    def test_stop_before_limit_cannot_claim_exhaustion(self):
        r = self.search("inconclusive", *self.actions, "--depth", "2", "--limit", "2")
        self.assertEqual((r["examined"], r["total"]), (2, 12))
        self.assertIn("limit", r["reason"])

    def test_bad_control_exception_or_non_boolean_is_not_a_bug(self):
        for body in ("return False", "return 1", "return None",
                     "raise AssertionError('unrelated')", "return not steps or 1/0"):
            with self.subTest(body=body):
                self.checker.write_text("def check(module, steps): " + body)
                self.search("inconclusive", "--action", "next")

    def test_disagreeing_replay_is_inconclusive(self):
        # The fixture records only a counter in the test's own temporary directory.
        state = self.root / "seen"
        self.checker.write_text(f"""
from pathlib import Path
def check(module, steps):
    flag = Path({str(state)!r})
    if not steps or flag.exists():
        return True
    flag.touch()
    return False
""")
        data = self.search("inconclusive", "--action", "next")
        self.assertIn("replay", data["reason"])

    def test_unsafe_input_paths_and_bad_bounds_do_not_run(self):
        self.checker.write_text("raise RuntimeError('must not run')")
        for option in (("--include", "../other.py"), ("--limit", "0"), ("--depth", "9"),
                       ("--timeout", "nan"), ("--action", "same")):
            data = self.search("inconclusive", "--action", "same", *option)
            self.assertEqual(data["examined"], 0)

    @unittest.skipUnless(shutil.which("node"), "node unavailable")
    def test_async_javascript_false_and_thrown_error_are_different(self):
        self.source = self.root / "rule.cjs"
        self.source.write_text("module.exports = n => n > 1")
        self.checker = self.root / "check.cjs"
        self.checker.write_text("""
exports.check = async (module, steps) => steps.every(n => module.default(n) === (n > 0))
""")
        result = self.search("counterexample", "--boundary", "0", "--depth", "1")
        self.assertEqual(result["steps"], [1])
        self.checker.write_text("exports.check = async () => {throw new Error('test')}")
        self.search("inconclusive", "--action", "web")
        self.checker.write_text("""
exports.check = (_, steps) => {
  if (!steps.length) return true
  setImmediate(() => { throw Error('late error') })
  return false
}
""")
        self.search("inconclusive", "--action", "web")
