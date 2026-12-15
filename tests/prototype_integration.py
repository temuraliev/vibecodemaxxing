"""Opt-in offline Chrome checks for both clients. Never run from Stop."""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import test_progress
from collected import browser_timeout


PAGE = """<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
<button id="add" onclick="document.querySelector('#sum').textContent='Готово'">Добавить</button>
<output id="sum">Пусто</output>"""
ACTION = json.dumps(dict(click="#add", result="#sum", expected="Готово"))


class PrototypeIntegration(unittest.TestCase):
    def example(self, codex):
        case = test_progress.ProgressTests("test_registered_commands")
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.client(codex)
        if os.environ.get("VIBECODE_BROWSER_TIMEOUT"):
            case.command_timeout = browser_timeout() + 15
        for key in ("VIBECODE_PLAYWRIGHT_CORE", "VIBECODE_CHROME", "VIBECODE_BROWSER_TIMEOUT"):
            if key in os.environ:
                case.env[key] = os.environ[key]
        case.start("Создай Telegram Mini App")
        case.mark("options", "a", "b", "c", "src/Demo.html", "src/Demo.html.ui-test.json")
        case.ask("давай второй")
        spec = case.src / "Demo.html.ui-test.json"
        self.assertFalse(case.write("src/Demo.html.ui-test.json"))
        spec.write_text(ACTION)
        self.assertFalse(case.write())
        case.screen.write_text(PAGE)
        return case, spec

    def test_only_a_visible_change_on_both_sizes_can_reach_approval(self):
        for codex in (True, False):
            with self.subTest(codex=codex):
                case, spec = self.example(codex)
                case.screen.write_text(PAGE.replace("Пусто", "Готово"))
                self.assertIn("already visible", case.mark("test-prototype", code=2)["reason"])
                case.screen.write_text(PAGE.replace("document.", "if(innerWidth < 700) document."))
                self.assertIn("desktop", case.mark("test-prototype", code=2)["reason"])
                self.assertIsNone(case.mark("status")["tested"])
                case.screen.write_text(PAGE)
                for path in (case.screen, spec):
                    self.check_action(case)
                    original = path.read_text()
                    path.write_text(original + " ")
                    stale = case.mark("status")
                    self.assertEqual((stale["step"], stale["tested"], stale["views"]), ("prototype", None, []))
                    path.write_text(original)
                    case.ask("утверждаю эталон")
                    self.assertTrue(case.write("src/Other.html"))
                    self.assertIsNone(case.mark("status")["tested"])
                self.check_action(case)
                case.ask("утверждаю эталон")
                self.assertFalse(case.write("src/Other.html"))

    def check_action(self, case):
        proof = case.mark("test-prototype")
        self.assertEqual(proof["step"], "prototype")
        self.assertEqual(proof["tested"], proof["snapshot"])
        self.assertEqual(set(proof["shots"]), {"mobile", "desktop"})
        folder = Path(proof["shots"]["mobile"]).parent
        self.assertFalse(folder.is_relative_to(case.root))
        self.addCleanup(shutil.rmtree, folder)
        for device, shot in proof["shots"].items():
            state = case.mark("checked", device, proof["snapshot"], shot)
        self.assertEqual(state["step"], "reference")
        self.assertTrue(case.write("src/Other.html"))

    def test_changed_during_collection(self):
        case, spec = self.example(True)
        run = subprocess.run

        def finish(command, *args, **kwargs):
            result = run(command, *args, **kwargs)
            if any(str(arg).endswith("/tools/prototype.py") for arg in command):
                self.assertEqual(result.returncode, 0)
                shots = json.loads(result.stdout)["shots"]
                self.addCleanup(shutil.rmtree, Path(shots["mobile"]).parent)
                changed.write_text(changed.read_text() + " ")
            return result

        for changed in (case.screen, spec):
            with patch.object(subprocess, "run", finish):
                self.assertIn("changed during", case.mark("test-prototype", code=2)["reason"])
            self.assertIsNone(case.mark("status")["tested"])


if __name__ == "__main__":
    unittest.main()
