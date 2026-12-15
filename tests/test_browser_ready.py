"""Quick diagnostics never launch an installed browser in the normal test suite."""
import os
import sys
from pathlib import Path
from unittest.mock import patch

from test_harness import HOOKS, ProjectFixture

TOOLS = HOOKS.parent / "tools"
sys.path.insert(0, str(TOOLS))
import collect
import collected
import prototype


class BrowserReadiness(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.env.update(HOME=str(self.temp), VIBECODE_CHROME=str(self.temp / "unavailable-chrome"))
        self.env["VIBECODE_PLAYWRIGHT_CORE"] = str(self.temp / "unavailable-core")
        self.script(self.temp / "node", "exit 1")

    def test_explicit_browser_budget_stays_bounded(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual((collected.browser_timeout(), collected.browser_timeout(3)), (40, 80))
            os.environ["VIBECODE_BROWSER_TIMEOUT"] = "120"
            self.assertEqual(collected.browser_timeout(), 120)
            for value in ("301", "0", "-1", "inf", "0.5"):
                os.environ["VIBECODE_BROWSER_TIMEOUT"] = value
                with self.assertRaises(ValueError):
                    collected.browser_timeout()

    def test_explicit_missing_runtime_never_falls_back_or_edits_project(self):
        args = [sys.executable, "-IB", TOOLS / "prototype.py", "--check-browser"]
        for flag, available in [("VIBECODE_CHROME", False), ("VIBECODE_PLAYWRIGHT_CORE", True)]:
            if available:
                self.script(Path(self.env["VIBECODE_CHROME"]), "exit 1")
            result = self.invoke(args, code=2)
            self.assertEqual(result["status"], "unavailable")
            self.assertIn(flag, result["error"])
        self.invoke([*args, "page.html"], code=2)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertFalse(Path(self.env["VIBECODE_QUALITY_STATE_FILE"]).exists())

    def test_t3_packages_are_chosen_by_version_when_there_is_no_explicit_path(self):
        for version in ("0.10.3", "0.9.9", "latest"):
            core = self.temp / ".t3/runtime/versions" / version / "node_modules/playwright-core"
            core.mkdir(parents=True)
            (core / "package.json").write_text("{}")
            chrome = self.temp / ".t3/tools/chrome-headless-shell/linux64" / (version + ".1")
            chrome.mkdir(parents=True)
            self.script(chrome / "chrome-headless-shell", "exit 1")
        with (patch.dict(os.environ, dict(HOME=str(self.temp), PATH=str(self.temp)), clear=True),
              patch.object(sys, "platform", "linux")):
            command = collect.browser_runtime()
            self.assertIn("/0.10.3/", command[2])
            self.assertIn("/0.10.3.1/", command[3])

    def test_probe_uses_offline_action_and_discards_observations(self):
        def observe(steps, origin, folder):
            self.assertIsNone(origin)
            self.assertEqual(len(steps), 1)
            self.assertIn("onclick", steps[0]["html"])
            self.assertNotIn("http", steps[0]["html"])
            (folder / "test.png").touch()
            return [dict(device=device) for device in ("mobile", "desktop")]

        with patch.object(collect, "run_browser", side_effect=observe) as call:
            result = prototype.check_browser()
            self.assertEqual(result, {"status": "passed", "devices": ["mobile", "desktop"]})
            self.assertFalse(call.call_args.args[2].exists())

    def test_missing_action_never_passes(self):
        with patch.object(collect, "run_browser", return_value=[dict(device="mobile")]):
            with self.assertRaises(ValueError):
                prototype.check_browser()
