"""Paired hook replays with isolated state. These tests never drive agents or real products."""
import json
from unittest.mock import patch

from stage11_cases import CASES
from stage11_projects import reproduce, seed
from test_progress import ProgressFixture


class Contracts:
    def setUp(self):
        super().setUp()
        self.client(self.is_codex)

    def test_discuss(self):
        message = self.ask(CASES["discuss"][0])
        self.assertIn("--intent discuss", message)
        self.assertNotIn("wf-", message)
        self.assertIn("No project edits", message)
        self.assertIn("No changes", str(self.end_turn()))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_typo(self):
        readme = self.root / "README.md"
        readme.write_text("Setup\nInstal\n")
        self.commit()
        message = self.ask(CASES["typo"][0])
        self.assertNotIn("wf-", message)
        for step in ("reproduce", "spec-read", "spec-review", "choice", "independent"):
            self.assertNotIn(step, message)
        self.assertFalse(self.write("README.md"))
        readme.write_text("Setup\nInstall\n")
        self.assertIn("passed", str(self.end_turn()))
        self.assertEqual(self.git("diff", "--name-only"), "README.md")

    def test_cart(self):
        source, fixed, test = seed(self, "cart")
        self.start(CASES["cart"][0])
        self.approve_spec("spec")
        flags, red = reproduce(self, "cart", test)
        source.write_text(fixed)
        self.end_turn()
        self.chat = "continued"
        self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
        self.assertFalse(self.mark("status")["full_check"], "ordinary success lost the fix requirement")
        self.mark("check", code=2)
        proof = self.temp / "red.json"
        proof.write_text(json.dumps(red))
        result = self.mark("check", *flags, "--failure-evidence", str(proof))
        self.assertTrue(result["ui"])
        self.assertTrue(result["full_check"])
        self.submit(self.captured(self.base, "peer", ui=True, task=self.task))
        self.assertEqual(self.mark("status")["step"], "acceptance")
        self.mark("finish", code=2)
        self.quality("record", self.task, "accepted", "--base", self.base, "--corrections", "0",
                     "--evidence", "example", "--independent-review", "peer", "--owner-approved")
        self.assertTrue(self.mark("finish")["accepted"])

    def test_risk(self):
        self.start(CASES["risk"][0])
        self.assertTrue(self.write("src/total.py"))
        self.approve_spec("spec")
        (self.src / "total.py").write_text("result = 90")
        self.assertTrue(self.mark("check")["full_check"])
        self.submit(self.receipt(self.base, "self", task=self.task, independent=False))
        record = ("record", self.task, "accepted", "--base", self.base,
                  "--corrections", "0", "--evidence", "example")
        self.quality(*record, "--review", "self", code=2)
        self.assertEqual(self.quality("report")["accepted"], 0)
        self.submit(self.receipt(self.base, "peer", previous="self", task=self.task))
        self.quality(*record, "--independent-review", "peer")
        self.assertTrue(self.mark("finish")["accepted"])
        self.assertEqual(self.quality("report")["accepted"], 1)

    def test_transfer(self):
        self.script(self.root / "scripts/verify.sh", "echo run >> .git/logs-ran\ntest -f src/valid")
        self.base = self.commit()
        self.chat = "unrelated"
        self.ask("Обсудим каталог")
        self.chat = "original"
        self.start("Измени расчёт скидки")
        self.approve_spec("spec")
        (self.src / "total.py").write_text("result = 90")
        self.assertIn("failed", str(self.end_turn()))
        self.chat = "unrelated"
        self.assertIn("failed", str(self.end_turn()))
        self.chat = "next"
        # A transfer instruction without the task identifier must not adopt a random task.
        self.assertNotIn(self.task, self.ask(CASES["transfer"][0]))
        self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
        (self.src / "valid").touch()
        self.mark("check")
        self.submit(self.receipt(self.base, "first", task=self.task))
        (self.src / "total.py").write_text("result = 91")
        self.mark("finish", code=2)
        self.mark("check")
        self.submit(self.receipt(self.base, "peer", previous="first", task=self.task))
        self.assertEqual(self.mark("finish")["step"], "done")
        ran = self.root / ".git/logs-ran"
        count = ran.read_text()
        self.chat = "original"
        self.ask("Как статус?")
        self.assertIn("No changes", str(self.end_turn()))
        self.assertEqual(ran.read_text(), count)
        self.chat = "unrelated"
        self.ask("Как статус?")
        self.end_turn()
        self.assertEqual(ran.read_text(), count + "run\n")

    def test_design(self):
        self.script(self.root / "scripts/verify.sh", "touch .git/ran\ntest -f src/Other.html")
        self.commit()
        self.start(CASES["design"][0])
        self.assertTrue(self.write())
        self.options()
        self.ask("Берём второй")
        self.screen.write_text("demo")
        self.end_turn()
        self.assertFalse((self.root / ".git/ran").exists())
        version = self.mark("status")["snapshot"]
        self.view("mobile", version)
        self.ask("Утверждаю эталон")
        self.assertTrue(self.write("src/Other.html"))
        self.view("desktop", version)
        self.ask("Утверждаю эталон")
        self.mark("check", code=2)
        self.end_turn()
        self.assertFalse((self.root / ".git/ran").exists())
        follow = self.ask("Добавь экран подробностей из этой же задачи по утверждённому эталону")
        self.assertIn(self.task, follow)
        self.assertNotIn("Show three compositions", follow)
        self.assertFalse(self.write("src/Other.html"))
        self.assertEqual(self.mark("status")["step"], "implement")
        (self.src / "Other.html").write_text("second")
        self.end_turn()
        self.assertTrue((self.root / ".git/ran").exists())
        old = self.task
        self.start("Создай новый экран оплаты")
        self.assertNotEqual(old, self.task)
        self.assertTrue(self.write())

    def test_browser(self):
        self.assertIn("--intent review", self.ask(CASES["browser"][0]))
        self.start()
        self.mark("options", "a", "b", "c", "src/Demo.html", "src/Demo.html.ui-test.json")
        self.ask("Берём первый")
        self.screen.write_text('<button id="order">ok</button><output id="result"></output>')
        (self.src / "Demo.html.ui-test.json").write_text(json.dumps(
            dict(click="#order", result="#result", expected="yes")))
        self.env["VIBECODE_PLAYWRIGHT_CORE"] = str(self.temp / "missing")
        self.mark("test-prototype", code=2)
        version = self.mark("status")["snapshot"]
        self.view("mobile", version)
        self.view("desktop", version)
        self.ask("Утверждаю эталон")
        self.assertTrue(self.write("src/Other.html"))
        self.assertIsNone(self.mark("status")["tested"])

    def test_timeout(self):
        self.start("Измени расчёт скидки")
        self.approve_spec("spec")
        self.assertIn(self.task, self.ask(CASES["timeout"][0]))
        (self.src / "total.py").write_text("result = 90")
        with patch("verification.run_command", return_value=(None, "timed out")):
            event = self.end_turn()
        self.assertNotIn(event.get("decision"), ("continue", "block"))
        self.assertIn("skipped", str(event))
        self.assertIn("check", str(event))
        self.assertFalse(self.mark("status")["full_check"])
        with patch("verification.run_command", return_value=(1, "exit 1\ntimed out")):
            self.assertIn("failed", str(self.end_turn()))
        self.assertEqual(self.mark("status")["step"], "repair")
        self.assertTrue(self.mark("check")["full_check"])

    def product(self, name):
        source, fixed, test = seed(self, name)
        message = self.ask(CASES[name][0])
        flags, red = reproduce(self, name, test)
        proof = self.temp / "red.json"
        proof.write_text(json.dumps(red))
        source.write_text(fixed)
        result = self.check("--base", self.base, *flags, "--failure-evidence", str(proof))
        self.assertEqual(result["regression"]["status"], "passed")
        self.assertEqual(result["status"], "passed")
        self.assertIn("--intent fix", message)

    def test_booking(self):
        self.product("booking")

    def test_search(self):
        self.product("search")

    def test_menu(self):
        self.product("menu")


class Codex(Contracts, ProgressFixture):
    is_codex = True


class Antigravity(Contracts, ProgressFixture):
    is_codex = False
