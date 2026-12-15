"""Keep CLI contracts while avoiding hundreds of redundant interpreter launches."""
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from test_harness import HOOKS, ProjectFixture


class RunnerBudget(ProjectFixture):
    def setUp(self):
        super().setUp()
        (self.src / "example.py").write_text("value = 1")
        self.commit()

    def cli(self, name, *args, code=0):
        return self.invoke([sys.executable, "-B", HOOKS / name, *args], code=code)

    def test_repeated_queries_reuse_imports(self):
        scope = self.cli("verification.py", "--scope")
        report = self.cli("quality.py", "report")
        with patch.object(subprocess, "Popen", wraps=subprocess.Popen) as calls:
            for _ in range(2):
                self.assertEqual(self.check("--scope"), scope)
                self.assertEqual(self.quality("report"), report)
        # Compare starts, not a wall-clock threshold affected by unrelated machine load.
        starts = [c.args[0] for c in calls.call_args_list if c.args and c.args[0][0] == sys.executable]
        if starts:
            self.fail("repeated-cli-startup")

    def test_real_exit_codes_and_file_effects(self):
        for code in (0, 1):
            self.script(self.root / "scripts/verify.sh", f"echo {code} >> .git/effects\nexit {code}")
            outside = self.cli("verification.py", code=code)
            inside = self.check(code=code)
            self.assertEqual(inside["status"], outside["status"])
            self.assertEqual(inside["checks"], outside["checks"])
        self.assertEqual((self.root / ".git/effects").read_text().splitlines(), ["0", "0", "1", "1"])
        for name, run, args in (("verification.py", self.check, ("--scope", "--base", "missing-ref")),
                                ("quality.py", self.quality, ("link", "unknown", "not-a-test"))):
            outside = self.cli(name, *args, code=2)
            self.assertEqual(run(*args, code=2), outside)

    def test_calls_do_not_leak_their_process_state(self):
        original = (Path.cwd(), os.environ.copy(), sys.argv, sys.stdin, sys.stdout, sys.stderr)
        other = self.temp / "other"
        other.mkdir()
        self.git("init", "-q", str(other))
        for folder in (other, self.src):
            with patch.object(self, "src", folder):
                self.env["VIBECODE_QUALITY_STATE_FILE"] = str(self.temp / (folder.name + ".json"))
                self.assertEqual(self.check("--scope")["root"], str(other if folder == other else self.root))
                self.assertEqual(self.quality("report"), self.cli("quality.py", "report"))
                self.assertEqual((Path.cwd(), os.environ.copy(), sys.argv, sys.stdin, sys.stdout, sys.stderr),
                                 original)
