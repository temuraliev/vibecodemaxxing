"""Exercise the POSIX ledger locks and handoff with independent CLI processes."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import select
import subprocess
import sys
import unittest

from test_progress import HOOKS, ProgressFixture, progress


@unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX workflow locks")
class ConcurrentWorkflow(ProgressFixture):
    def pipe(self, name):
        path = self.root / ".git" / name
        os.mkfifo(path)
        fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        self.addCleanup(os.close, fd)
        return fd

    def cli(self, name, args, expected):
        result = subprocess.run([sys.executable, "-B", HOOKS / (name + ".py"), *args],
                                cwd=self.root, env=self.env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=45)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def step(self, chat, command, expected):
        event = (dict(session_id=chat, hook_event_name="UserPromptSubmit") if self.codex
                 else dict(conversationId=chat))
        return self.cli("progress", [self.task, command, "--session", progress.session(event, self.root)], expected)

    def overlap(self, codex):
        self.client(codex)
        self.script(self.root / "scripts/verify.sh", """set -eu
if ! test -f .git/continue; then
    echo running > .git/running
    read answer < .git/go
    test "$answer" = green
fi""")
        self.base = self.commit()
        self.start("Измени расчёт скидки")
        self.approve_spec("spec")
        (self.src / "total.py").write_text("result=90")
        self.submit(self.receipt(self.base, "initial", task=self.task))
        started, go = self.pipe("running"), self.pipe("go")
        accept = ["record", self.task, "accepted", "--base", self.base, "--independent-review", "initial",
                  "--corrections", "0", "--evidence", "synthetic"]
        # The script pauses outside the locks. Neither timing nor a mocked verdict selects the winner.
        with ThreadPoolExecutor(max_workers=8) as pool:
            result = pool.submit(self.step, self.chat, "check", 2)
            try:
                self.assertTrue(select.select([started], [], [], 25)[0])
                self.assertEqual(os.read(started, 100).strip(), b"running")
                attempts = [pool.submit(self.cli, "quality", accept, 2) for _ in range(5)]
                snap = pool.submit(self.step, self.chat, "status", 0)
                close = pool.submit(self.step, self.chat, "finish", 2)
                self.assertEqual(snap.result(25)["step"], "checking")
                self.assertFalse(close.result(25).get("accepted"))
                for attempt in attempts:
                    self.assertIn("check", attempt.result(25)["error"].lower())
                self.assertEqual(self.cli("quality", ["report"], 0)["accepted"], 0)
                self.chat = "resumed"
                self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
            finally:
                os.write(go, b"green\n")
            self.assertIn("Workflow changed during verification", result.result(30)["reason"])
        self.assertFalse(self.step(self.chat, "status", 0)["full_check"])
        (self.root / ".git/continue").touch()
        self.assertTrue(self.step(self.chat, "check", 0)["full_check"])
        self.assertEqual(self.cli("quality", accept, 0)["accepted"], 1)
        self.assertEqual(self.step(self.chat, "finish", 0)["step"], "done")

    def test_codex(self):
        self.overlap(True)

    def test_antigravity(self):
        self.overlap(False)
