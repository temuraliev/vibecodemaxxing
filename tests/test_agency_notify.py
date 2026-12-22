"""One message to the coordinator per stop. T3 is a local stand-in, nothing is sent anywhere."""
import argparse
import json
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import test_agency_operations as operations
import agency_notify
import agency_worker

THREAD = "mcp:coordinator-1"
T3 = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

here = Path(__file__).parent
args = sys.argv[1:]
assert "TEST_PRIVATE" not in os.environ and os.environ["HOME"]
mode = json.loads((here / "t3-mode").read_text())
sent = here / "t3-sent"
texts = json.loads(sent.read_text()) if sent.exists() else []
assert args[0] == "thread" and args[2] == "mcp:coordinator-1" and "--json" in args and "--wait" not in args
if args[1] == "show":
    with (here / "t3-looks").open("a") as log:
        print("look", file=log)
    if mode.get("down"):
        sys.exit("server is not running")
    visible = [] if mode.get("hidden") else texts + ["working"] * mode.get("later", 0)
    visible = visible[-int(args[args.index("--messages") + 1]):]
    print(json.dumps(dict(error=None, thread=dict(
        threadId=args[2], projectId=mode.get("project", "t3-demo"), archived=mode.get("archived", False),
        pendingRequestCount=mode.get("asking", 0), status="running"),
        messages=[dict(role="user", runId="r", text=text) for text in visible])))
else:
    assert args[1] == "send" and args[3] == "-"
    sent.write_text(json.dumps(texts + [sys.stdin.read()]))
    if mode.get("lost"):
        sys.exit("connection closed")
    print(json.dumps(dict(runId="r")))
'''
# The shipped pauses cover a minute and a half. Tests keep their number and shorten them.
FAST = ("import sys; sys.argv = sys.argv[1:]; sys.path.insert(0, sys.argv[0].rsplit('/', 1)[0]); "
        "import agency_worker as worker; assert worker.NOTICE_PAUSES == (0, 15, 60); "
        "worker.NOTICE_PAUSES = (0, .2, .2); worker.main()")


class Notify(unittest.TestCase):
    def setUp(self):
        fixture = operations.Operations()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.temp = fixture.temp
        self.t3 = self.temp / "t3-fixture"
        self.t3.write_text(T3)
        self.t3.chmod(0o700)
        self.chat()

    def chat(self, **mode):
        (self.temp / "t3-mode").write_text(json.dumps(mode))

    def command(self, *options):
        base = self.fixture.command()
        return [sys.executable, "-IB", "-c", FAST, *base[2:], "--t3", str(self.t3), "--thread", THREAD, *options]

    def work(self, mode, *options, code=0):
        self.fixture.mode.write_text(mode)
        result = subprocess.run(self.command(*options), cwd=self.fixture.src, env=self.fixture.env, text=True,
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout.splitlines()[-1])

    def sent(self):
        path = self.temp / "t3-sent"
        return json.loads(path.read_text()) if path.exists() else []

    def looks(self):
        path = self.temp / "t3-looks"
        return len(path.read_text().splitlines()) if path.exists() else 0

    def wait_for(self, condition):
        for _ in range(200):
            if condition():
                return
            time.sleep(.05)
        self.fail("condition not reached")

    def test_one_message_per_transition(self):
        self.fixture.approve(self.fixture.plan(interval=60))
        self.assertEqual(self.work("ok", "--once")["state"], "running")
        self.assertEqual(self.looks(), 0, "nothing to report while work continues")
        self.assertEqual(self.work("ok")["state"], "candidate")
        message, = self.sent()
        for text in ("Автоматическое уведомление", "не сообщение владельца", "не согласование",
                     "demo", "invoice", "candidate", str(self.fixture.root)):
            self.assertIn(text, message)
        self.assertNotIn("checked", message)
        self.fixture.change("check-now", {"id": "again"})
        self.assertEqual(self.work("ok")["checks"], 2)
        self.assertEqual(len(self.sent()), 1, "a repeated check is not a new stop")
        self.fixture.change("check-now", {"id": "broken"})
        self.assertEqual(self.work("fail")["reason"], "monitor_failed")
        self.assertEqual(len(self.sent()), 2)
        self.assertIn("monitor_failed", self.sent()[1])
        self.work("fail")
        self.assertEqual(len(self.sent()), 2)

    def test_flags_are_a_pair_and_silence_is_the_default(self):
        self.fixture.approve(self.fixture.plan())
        base = self.fixture.command()
        for extra in (["--t3", str(self.t3)], ["--thread", THREAD], ["--t3", "t3-fixture", "--thread", THREAD],
                      ["--t3", str(self.fixture.src / "note"), "--thread", THREAD]):
            result = subprocess.run(base + extra, cwd=self.fixture.src, env=self.fixture.env, capture_output=True,
                                    timeout=30)
            self.assertEqual(result.returncode, 2)
        self.assertFalse((self.temp / "calls").exists())
        self.assertEqual(self.fixture.worker("ok")["state"], "candidate")
        self.assertEqual((self.sent(), self.looks()), ([], 0))

    def test_open_question_is_never_answered_and_the_next_start_delivers(self):
        self.fixture.approve(self.fixture.plan())
        self.chat(asking=1)
        self.assertEqual(self.work("ok", code=3)["state"], "candidate")
        self.assertEqual((self.sent(), self.looks()), ([], 3))
        self.chat()
        calls = self.fixture.calls()
        self.assertEqual(self.work("ok")["state"], "candidate")
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.fixture.calls(), calls)

    def test_foreign_archived_and_unreachable_chats_receive_nothing(self):
        self.fixture.approve(self.fixture.plan())
        for mode in (dict(project="other"), dict(archived=True), dict(down=1)):
            self.chat(**mode)
            result = self.work("ok", code=3)
            self.assertEqual(result["state"], "candidate", "the case does not depend on the message")
        self.assertEqual(self.sent(), [])

    def test_lost_reply_is_recognized_by_its_mark(self):
        self.fixture.approve(self.fixture.plan())
        self.chat(lost=1)
        self.work("ok")
        self.assertEqual(len(self.sent()), 1)
        self.chat()
        self.work("ok")
        self.assertEqual(len(self.sent()), 1)

    def test_mark_is_found_behind_the_replies_of_a_busy_chat(self):
        self.fixture.approve(self.fixture.plan())
        self.chat(lost=1, later=60)
        self.work("ok")
        self.assertEqual(len(self.sent()), 1)

    def test_restart_after_a_crash_reports_it_and_does_not_repeat_the_step(self):
        self.fixture.approve(self.fixture.plan())
        self.fixture.mode.write_text("orphan")
        crashed = subprocess.run(self.command(), cwd=self.fixture.src, env=self.fixture.env, capture_output=True,
                                 timeout=60)
        self.assertEqual((crashed.returncode, self.sent()), (-9, []))
        self.assertEqual(self.work("ok"), {"state": "blocked", "reason": "uncertain"})
        message, = self.sent()
        self.assertIn("uncertain", message)
        self.assertEqual([kind for kind, *_ in self.fixture.calls()], ["engineer"])

    def test_case_settled_during_the_look_receives_no_old_message(self):
        self.fixture.approve(self.fixture.plan())
        self.fixture.worker("crash")
        case = self.fixture.case()
        args = argparse.Namespace(approval=case["approval"], t3=str(self.t3), thread=THREAD)
        journal, = (self.fixture.home / ".local/state/vibecode-harness/agency").glob("*.json")
        actor = json.loads(journal.read_text())["cases"][-1]["actor"]

        def look(*_):
            self.fixture.change("reconcile", dict(request=self.fixture.calls()[0][2], evidence="checked-copy"))
            return "open"

        with patch.dict(os.environ, self.fixture.env), patch.object(agency_notify, "look", look):
            self.assertIs(agency_worker.announce(self.fixture.root, actor, args), False)
        self.assertEqual(self.sent(), [])

    def test_unconfirmed_messages_are_bounded_across_restarts(self):
        self.fixture.approve(self.fixture.plan())
        self.chat(lost=1, hidden=1)
        for _ in range(3):
            self.work("ok", code=3)
        self.assertEqual(len(self.sent()), 3)

    def test_changed_case_cancels_a_stale_message(self):
        self.fixture.approve(self.fixture.plan())
        self.chat(asking=1)
        command = self.command()
        command[3] = command[3].replace("(0, .2, .2)", "(0, 1, 1)")
        self.fixture.mode.write_text("fail")
        with subprocess.Popen(command, cwd=self.fixture.src, env=self.fixture.env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as service:
            self.wait_for(self.looks)
            self.fixture.change("propose", self.fixture.plan())
            self.chat()
            service.communicate(timeout=30)
        self.assertEqual(service.returncode, 0)
        self.assertEqual(self.sent(), [])

    def test_service_keeps_working_and_delivers_after_the_owner_answers(self):
        self.fixture.approve(self.fixture.plan())
        self.chat(asking=1)
        self.fixture.mode.write_text("ok")
        # One second between service passes keeps this test short without changing the shipped value.
        command = self.command("--serve")
        command[3] = command[3].replace("worker.main()", "worker.SERVE_PAUSE = .2; worker.main()")
        with subprocess.Popen(command, cwd=self.fixture.src, env=self.fixture.env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL) as service:
            try:
                self.wait_for(lambda: self.looks() >= 5)
                self.assertIsNone(service.poll())
                self.assertEqual(self.sent(), [])
                self.chat()
                self.wait_for(self.sent)
                looks = self.looks()
                time.sleep(1)
                self.assertEqual((len(self.sent()), self.looks()), (1, looks))
                self.assertIsNone(service.poll())
            finally:
                service.terminate()

    def test_message_is_neither_a_task_nor_an_approval_for_the_hooks(self):
        self.fixture.approve(self.fixture.plan())
        self.work("fail")
        self.work("ok")
        message, = self.sent()
        before = self.fixture.case()
        cards = list(self.fixture.home.glob("**/progress/*.json"))
        reply = self.fixture.ask(message)
        self.assertNotIn("wf-", reply)
        self.assertNotRegex(reply, r"--intent (?!discuss)")
        self.assertEqual(list(self.fixture.home.glob("**/progress/*.json")), cards)
        self.assertEqual(self.fixture.case(), before)
        self.assertNotIn(before["approval"], message)
