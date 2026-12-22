"""Exercise dispatch boundaries with disposable projects. No runtime is started."""
import json
import subprocess
import sys

import test_agency_flow as flow
from test_progress import HOOKS, ProgressFixture

CLI = HOOKS.parent / "tools/resources.py"


class AgencyBudget(ProgressFixture):
    agency = flow.AgencyFlow.agency
    case = flow.AgencyFlow.case
    change = flow.AgencyFlow.change
    open_case = flow.AgencyFlow.open_case
    approve = flow.AgencyFlow.approve

    def plan(self, **kw):
        return dict(flow.sample_plan(), steps=[
            dict(id=role, role=role, task="Проверить", accept="Есть отчёт")
            for role in ("qa", "architecture", "product")], **kw)

    def test_limit_at_reservation_and_repeat(self):
        self.open_case()
        self.approve(self.plan())
        jobs = [dict(id=k, client="codex") for k in ("qa", "architecture", "product")]
        first = self.change("reserve", jobs[0])["delivery"]
        self.change("reserve", jobs[1])
        queue = self.case()["queue"]
        self.assertEqual(queue["ready"], [], "third dispatch must wait")
        self.assertEqual(queue["resources"]["active"], 2)
        self.change("reserve", jobs[2], error=True)
        self.assertEqual(self.change("reserve", jobs[0])["delivery"], first)
        link = dict(id="qa", request=first["clientRequestId"], space="t3-demo", thread="t", run="r")
        self.change("dispatch", link)
        self.change("continue-run", dict(link, previous="r", run="r2"))
        self.change("result", dict(link, run="r2", status="completed", summary="Сверено", evidence="ok"))
        queue = self.case()["queue"]
        self.assertEqual(queue["ready"], ["product"])
        self.assertEqual(queue["resources"]["steps"]["qa"]["used"], 1)

    def test_stalled_work_does_not_restart_on_resolution(self):
        self.client(False)
        self.open_case()
        self.approve(self.plan())
        job = dict(id="qa", client="antigravity")
        for i in range(2):
            request = self.change("reserve", job)["delivery"]["clientRequestId"]
            link = dict(id="qa", request=request, space="t3-demo", thread="t", run="r" + str(i))
            self.change("dispatch", link)
            self.change("result", dict(link, status="failed", summary="Сбой", evidence="error"))
            self.change("resolve", dict(id="qa", request=request, evidence="checked"))
        queue = self.case()["queue"]
        self.assertEqual(queue["resources"]["steps"]["qa"]["pause"], "no_progress")
        self.assertIn("product", queue["ready"])
        self.change("reserve", job, error=True)
        self.change("propose", self.plan())
        self.change("reserve", job, error=True)
        self.ask(self.case()["reply"])
        self.assertIn("qa", self.case()["queue"]["ready"])

    def test_approved_settings_withdrawal_and_invalid_values(self):
        self.open_case()
        config = dict(size="light", attempts=1, parallel=1)
        for bad in (dict(config, parallel=True), dict(config, size="other"), dict(config, attempts=0),
                    dict(config, attempts=3), dict(config, parallel=3), None, []):
            self.change("propose", self.plan(resources=bad), error=True)
        self.approve(self.plan(resources=config))
        job = dict(id="qa", client="codex")
        queue = self.change("reserve", job)["queue"]
        self.assertEqual(queue["ready"], [])
        self.ask(queue["pending"][0]["withdraw"])
        queue = self.case()["queue"]
        self.assertEqual(queue["resources"]["steps"]["qa"]["pause"], "budget")
        self.assertIn("product", queue["ready"])
        self.change("reserve", job, error=True)


class OrdinaryBudget(ProgressFixture):
    def call(self, *args, cwd=None, invalid=False):
        result = subprocess.run([sys.executable, "-IB", CLI, *args], env=self.env, cwd=cwd or self.root,
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 2 if invalid else 0, result.stderr)
        if invalid:
            self.assertFalse(result.stdout)
        else:
            return json.loads(result.stdout)

    def test_pre_review_accepts_only_the_exact_local_reservation(self):
        for codex in (True, False):
            self.client(codex)
            self.start("Измени платёжную логику в хуке")
            cmd = f"python3 -IB {CLI} reserve {self.task} read-1 qa complex"
            self.assertFalse(self.bash(cmd), "QA reservation must work before spec-read")
            for bad in (cmd + " && touch test", cmd.replace(self.task, "other"),
                        cmd.replace(str(CLI), "/tmp/resources.py"), cmd + " > file"):
                self.assertTrue(self.bash(bad))
            self.assertTrue(self.write())

    def test_lost_reply_and_last_slot_shared_by_worktrees(self):
        other = self.temp / "other"
        self.git("worktree", "add", "--detach", "-q", str(other))
        self.assertEqual(self.call("reserve", "a", "first", "qa", "light")["decision"], "reserved")
        self.call("result", "a", "first", "completed", "review-1")
        args = ("reserve", "a", "second", "qa", "light")
        self.assertEqual(self.call(*args)["decision"], "reserved")
        twice = self.call(*args, cwd=other)
        self.assertEqual(twice["decision"], "reconcile")
        self.assertEqual(twice["used"], 2)
        self.assertEqual(self.call("reserve", "a", "third", "qa", "light")["pause"], "budget")
        self.call("resume", "a", "1", "checked", invalid=True)
        workers = [subprocess.Popen([sys.executable, "-IB", CLI, "reserve", k, "key", "qa", "standard"],
                                    env=self.env, cwd=wd, text=True, stdout=subprocess.PIPE)
                   for k, wd in (("b", other), ("c", self.root))]
        decisions = [json.loads(p.communicate(timeout=20)[0])["decision"] for p in workers]
        self.assertEqual(sorted(decisions), ["busy", "reserved"], "only one free slot")
        self.call("result", "a", "second", "failed", "error-2")
        self.call("result", "a", "second", "failed", "error-2")
        self.call("result", "a", "second", "completed", "late", invalid=True)
        self.call("resume", "a", "1", "checked")
        self.call("resume", "a", "1", "stale", invalid=True)
        self.assertEqual(self.call(*args)["decision"], "closed")
        result = self.call("reserve", "a", "third", "qa", "light")
        self.assertEqual(result["used"], 1)
        self.assertEqual(result["history"][0]["evidence"], "review-1")
        self.assertEqual(result["decision"], "reserved")

    def test_never_store_resources_inside_any_worktree(self):
        linked = self.temp / "linked"
        self.git("worktree", "add", "-q", "--detach", str(linked))
        for home in (self.root, self.root / "profile", linked / "profile"):
            self.env["HOME"] = str(home)
            self.call("reserve", "task", "first", "qa", "standard", invalid=True)
            self.assertFalse((home / ".local").exists())

    def test_separate_git_dir_does_not_hide_primary_for_storage(self):
        self.git("init", "-q", "--separate-git-dir", str(self.temp / "metadata"))
        linked = self.temp / "linked"
        self.git("worktree", "add", "-q", "--detach", str(linked))
        for cwd in (self.root, linked):
            self.env["HOME"] = str(self.root / "profile")
            self.call("reserve", "task", "first", "qa", "standard", cwd=cwd, invalid=True)
            self.assertFalse((self.root / "profile").exists())
        self.env["HOME"] = str(self.home)
        self.assertEqual(self.call("reserve", "task", "first", "qa", "standard")["decision"], "reserved")
        self.assertEqual(self.call("reserve", "task", "first", "qa", "standard", cwd=linked)["decision"],
                         "reconcile")

    def test_stall_is_latched_and_history_is_private(self):
        for key in ("first", "second", "third"):
            self.call("reserve", "task", key, "engineer", "complex")
            if key != "first":
                self.call("result", "task", key, "failed", "failure-" + key)
        self.assertEqual(self.call("status", "task")["pause"], "no_progress")
        self.call("result", "task", "first", "completed", "ok")
        self.assertEqual(self.call("reserve", "task", "fourth", "qa", "complex")["decision"], "paused")
        self.call("reserve", "task", "fourth", "qa", "light", invalid=True)
        self.assertEqual(self.call("resume", "task", "1", "new-plan")["used"], 0)
        journal, = self.home.rglob("*.json")
        self.assertEqual(journal.stat().st_mode & 0o077, 0)
        journal.write_text("{")
        self.call("reserve", "task", "x", "qa", "complex", invalid=True)
        self.assertEqual(journal.read_text(), "{")
        self.assertEqual(self.git("status", "--porcelain"), "")
