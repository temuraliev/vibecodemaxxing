"""Lifecycle of the design choice and the declared prototype action in both clients."""
from test_progress import HOOKS, ProgressFixture, png


class DesignControls(ProgressFixture):
    def test_only_documented_design_reads_while_waiting(self):
        tools = HOOKS.parent / "tools"
        image = self.temp / "screen.png"
        image.write_bytes(png(bytes(4)))
        for codex in (True, False):
            self.client(codex)
            self.start("Создай новый сайт")
            reads = [f"python3 -B {tools}/visual.py list",
                     f"python3 -B {tools}/visual.py inspect '{image}'",
                     f'python3 -IB {tools}/design.py typography "sports cyrillic" --limit 2',
                     f"python3 -B {tools}/handoff.py resume demo-one",
                     f"python3 -IB {tools}/prototype.py --check-browser"]
            rejected = [reads[0] + " && touch other", reads[1] + " extra", reads[2] + " --limit 0",
                        reads[2].replace("typography", "command"), reads[0].replace(str(tools), "/tmp"),
                        reads[0].replace("list", "approve demo fake.png --owner-approved"),
                        reads[3].replace("resume", "save"), reads[3] + " --cwd elsewhere",
                        reads[4] + " page.html", reads[4].replace("-IB", "-B"),
                        reads[4].replace("--check-browser", "test.html test.html.ui-test.json"),
                        "node arbitrary.js", "./scripts/verify.sh", "python3 -B /tmp/other.py"]
            for command in reads + rejected:
                self.assertEqual(self.bash(command), command in rejected, command)
            self.options()
            self.ask("берём второй")
            for command in reads:
                self.assertFalse(self.bash(command), command)
            self.assertTrue(self.bash("./scripts/verify.sh"))
            self.assertTrue(self.write("src/Demo.html.ui-test.json"))

    def test_rejected_concepts_cannot_authorize_a_replacement_after_transfer(self):
        for codex in (True, False):
            self.client(codex)
            self.start("Создай сайт оплаты")
            self.options()
            self.ask("Предложи три других варианта, ни один не нравится")
            self.ask("берём второй")
            self.assertEqual(self.mark("status")["step"], "options")
            self.mark("options", "a", "b", "c", "src/Changed.html", code=2)
            self.mark("options", "map", "ticket", "poster", "src/Demo.html")
            self.chat = "next"
            self.ask("Продолжи задачу " + self.task)
            for refusal in ("ни один не подходит", "отклоняю все три из набора 1"):
                self.ask(refusal)
                self.assertEqual(self.mark("status")["options"], ["map", "ticket", "poster"])
            for msg in ("берём второй", "берём второй из набора 1", "давай",
                        "«берём второй из набора 2»", "не выбираю второй из набора 2"):
                self.ask(msg)
                self.assertIsNone(self.mark("status")["choice"], msg)
            self.ask("берём второй из набора 2")
            state = self.mark("status")
            self.assertEqual((state["step"], state["round"], state["choice"], state["base"]),
                             ("spec-read", 2, 2, self.base))
            self.assertTrue(self.write())
            self.mark("reopen-options", "2", code=2)
            self.approve_spec("review")
            self.assertFalse(self.write())
            self.assertTrue(self.write("src/Other.html"))

    def test_mix_requires_a_new_offer_and_versioned_choice(self):
        self.start()
        self.options()
        self.ask("Берём второй, но кнопку из первого")
        self.assertTrue(self.write())
        self.mark("reopen-options", "9", code=2)
        self.mark("reopen-options", "1")
        self.assertEqual(self.mark("status")["round"], 2)
        self.mark("options", "mix", "wide", "compact", "src/Demo.html")
        self.mark("reopen-options", "1", code=2)
        self.ask("отклоняю все три из набора 2")
        self.assertEqual(self.mark("status")["round"], 3)
        self.mark("options", "map", "list", "gallery", "src/Demo.html")
        self.ask("берём первый из набора 3")
        self.assertFalse(self.write())

    def test_observed_external_edit_invalidates_checks_without_advancing_transfer(self):
        self.start()
        self.options()
        self.ask("берём второй")
        self.screen.write_text("A")
        version = self.mark("status")["snapshot"]
        self.view("mobile", version)
        self.view("desktop", version)
        self.screen.write_text("B")
        self.assertEqual(self.mark("status")["views"], [])
        self.chat = "next"
        self.assertIn("stale", self.ask("Продолжи задачу " + self.task))
        self.screen.write_text("A")
        self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
        self.ask("утверждаю эталон")
        self.assertTrue(self.write("src/Other.html"))
        self.assertEqual(self.mark("status")["views"], [])

    def test_declared_check_is_scoped_and_two_pngs_cannot_replace_it(self):
        test = "src/Demo.html.ui-test.json"
        for codex in (True, False):
            self.client(codex)
            self.start("Создай новый сайт оплаты")
            self.mark("options", "a", "b", "c", "src/Demo.html", test)
            self.assertTrue(self.write(test))
            self.ask("давай второй")
            self.assertTrue(self.write(test))
            self.approve_spec("spec")
            self.assertFalse(self.write(test))
            self.assertFalse(self.write())
            self.assertTrue(self.write("src/Other.html.ui-test.json"))
            self.assertTrue(self.write("src/test.ts"))
            self.assertTrue(self.bash("node src/test.js"))
            self.assertFalse(self.bash(f"python3 -B {HOOKS}/progress.py {self.task} test-prototype"))
            self.screen.write_text("test page")
            spec = self.root / test
            spec.write_text('{"url":"external"}')
            current = self.mark("status")["snapshot"]
            self.view("mobile", current)
            self.assertEqual(self.view("desktop", current)["step"], "prototype")
            self.mark("test-prototype", code=2)
            self.ask("утверждаю эталон")
            self.assertTrue(self.write("src/Other.html"))
            spec.write_text("{}")
            self.assertEqual(self.mark("status")["views"], [])
            spec.unlink()
            spec.symlink_to(self.src / "note")
            self.assertTrue(self.write(test))
            self.mark("test-prototype", code=2)
            spec.unlink()

    def test_declared_check_cannot_designate_arbitrary_files(self):
        self.start()
        for page, file in (("src/Demo.html", "config.json"), ("src/Demo.html", "src/Demo.js"),
                           ("src/Demo.tsx", "src/Demo.tsx.ui-test.json"),
                           ("src/Demo.html", "src/../src/Demo.html.ui-test.json")):
            self.mark("options", "a", "b", "c", page, file, code=2)
        name = "src/Demo.html.ui-test.json"
        (self.root / name).write_text("{}")
        self.mark("options", "a", "b", "c", "src/Demo.html", name, code=2)
        self.assertTrue(self.write())
        self.assertTrue(self.write(name))
        (self.root / name).unlink()
        self.mark("options", "a", "b", "c", "src/Demo.html", name)
        self.mark("reopen-options", "1")
        self.mark("options", "d", "e", "f", "src/Demo.html", code=2)
        self.mark("options", "d", "e", "f", "src/Demo.html", name)
        self.ask("берём второй из набора 2")
        self.assertFalse(self.write(name))
        self.git("add", "src/note")
        (self.root / name).write_text("{}")
        self.git("add", name)
        self.assertTrue(self.write())
