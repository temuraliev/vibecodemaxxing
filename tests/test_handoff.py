"""An explicit transfer is private data and cannot change the review subject."""

import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from unittest.mock import patch

from test_harness import HOOKS, ProjectFixture

sys.path.insert(0, str(HOOKS.parent / "tools"))
import handoff


class HandoffTests(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.home = self.temp / "home"
        self.env["HOME"] = str(self.home)
        (self.root / "HANDOFF.md").write_text("existing notes")
        self.base = self.commit()
        self.file = self.src / "cart.py"
        self.file.write_text("before")
        self.head = self.commit()
        self.example = dict(target=self.scope(), goal="Cart totals", intent="fix",
                            initial=["unrelated local draft"], decisions=["round at checkout"],
                            done=["test added"], checks=dict(passed=["unit"], failed=["retry"],
                            pending=["review"]), next="Run the failing retry case")
        self.command = [sys.executable, "-B", HOOKS.parent / "tools/handoff.py"]

    def scope(self):
        return self.check("--scope", "--base", self.base)["review_target"]

    def run_local(self, *args, data=None, code=0):
        # Exercise the CLI and real Git with a temporary home. The race below uses two processes.
        argv = ["handoff.py", "--cwd", str(self.src), *args]
        stdin = io.TextIOWrapper(io.BytesIO(json.dumps(data).encode()))
        with patch.dict(os.environ, self.env, clear=True), patch.object(sys, "argv", argv), \
                patch.object(sys, "stdin", stdin), redirect_stdout(io.StringIO()) as out:
            status = handoff.main()
        self.assertEqual(status, code, out.getvalue())
        return json.loads(out.getvalue())

    def save(self, *args, data=None, code=0, task="demo"):
        return self.run_local("save", task, *args, data=self.example if data is None else data, code=code)

    def resume(self, task="demo", code=0):
        return self.run_local("resume", task, code=code)

    def test_external_note_preserves_subject_and_failed_checks(self):
        before = self.scope()
        saved = self.save()
        self.assertEqual(self.scope(), before)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual((self.root / "HANDOFF.md").read_text(), "existing notes")
        path, = self.home.rglob("*.json")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        result = self.resume()
        self.assertEqual(self.invoke([*self.command, "resume", "demo"]), result)
        self.assertEqual(result["status"], "current")
        self.assertEqual(result["revision"], saved["revision"])
        self.assertEqual(result["note"], self.example)
        self.assertEqual(result["note"]["target"]["base"], self.base)
        self.assertEqual(result["note"]["target"]["head"], self.head)
        self.assertFalse(result["authorizes_actions"])

    def test_scope_and_branch_drift_invalidate_resume(self):
        self.save()
        self.file.write_text("new")
        self.assertEqual(self.resume(code=1)["status"], "stale")
        self.save(code=2)
        self.git("add", "src/cart.py")
        self.file.write_text("before")
        self.assertEqual(self.resume(code=1)["status"], "stale")
        self.git("restore", "--staged", "src/cart.py")
        self.assertEqual(self.resume()["status"], "current")
        self.git("switch", "-q", "-c", "different")
        self.assertEqual(self.resume(code=1)["status"], "stale")
        self.file.write_text("new commit")
        self.commit()
        self.assertEqual(self.resume(code=1)["status"], "stale")

    def test_updates_guard_prior_note_task_and_original_base(self):
        rev = self.save()["revision"]
        self.save(task="other")
        note = dict(self.example, next="Resolve an assertion")
        self.save(data=note, code=2)
        self.save("--previous", rev, data=dict(note, target=self.check("--scope")["review_target"]), code=2)
        updated = self.save("--previous", rev, data=note)
        self.assertNotEqual(updated["revision"], rev)
        self.save("--previous", rev, code=2)
        self.assertEqual(self.resume()["note"], note)
        self.assertEqual(self.resume("other")["note"], self.example)
        self.assertEqual(self.resume("missing", 2)["status"], "error")

    def test_outside_only_and_corrupt_state_kept(self):
        self.env["HOME"] = str(self.root / ".private")
        self.save(code=2)
        self.assertFalse((self.root / ".private").exists())
        self.env["HOME"] = str(self.home)
        self.save(task="../bad", code=2)
        self.save(data=dict(self.example, token="unexpected"), code=2)
        rev = self.save()["revision"]
        path, = self.home.rglob("*.json")
        path.write_text("{bad")
        self.save("--previous", rev, code=2)
        self.assertEqual(path.read_text(), "{bad")
        path.unlink()
        dest = self.root / "HANDOFF.md"
        path.symlink_to(dest)
        self.save(code=2)
        self.resume(code=2)
        self.assertEqual(dest.read_text(), "existing notes")

    def test_parallel_saves_have_one_winner(self):
        cmd = [*self.command, "save", "demo"]
        args = dict(cwd=self.src, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True)
        with subprocess.Popen(cmd, **args) as a, subprocess.Popen(cmd, **args) as b:
            for proc in (a, b):
                proc.stdin.write(json.dumps(self.example))
                proc.stdin.close()
                proc.stdin = None
            results = [proc.communicate(timeout=10) for proc in (a, b)]
            self.assertEqual(sorted([a.returncode, b.returncode]), [0, 2], results)
        self.assertEqual(self.resume()["note"], self.example)
