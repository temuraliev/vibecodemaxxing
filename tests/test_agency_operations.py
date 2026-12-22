"""Black box operations on temporary Git repositories with local, deterministic actors."""
import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

import test_agency_flow as flow
from test_progress import ProgressFixture, ROOT, HOOKS

TOOLS = HOOKS.parent / "tools"
sys.path.insert(0, str(TOOLS))
import agency_worker
ADAPTER = '''#!/usr/bin/env python3
import json, os, signal, sys, time
from pathlib import Path

here = Path(__file__).parent
kind = Path(__file__).name
row = json.load(sys.stdin)
key = row["id"]
mode = (here / "mode").read_text()
assert "TEST_PRIVATE" not in os.environ
assert ".vibe-private" not in str(row) and "other-note" not in str(row)
with (here / "calls").open("a") as log:
    print(json.dumps([kind, key, row["request"], str(Path.cwd()), row["version"]]), file=log)
if kind == "check":
    if mode == "hang":
        time.sleep(2)
    sys.exit(int(mode == "fail" or "red" in Path("src/note").read_text()))
result = dict(request=row["request"], version=row["version"], summary="checked",
              tokens=23, usd_micros=100, decision="ready")
if kind == "engineer":
    if mode == "parallel" and key in ("first", "second"):
        (here / key).touch()
        other = "second" if key == "first" else "first"
        for tick in range(150):
            if (here / other).exists():
                break
            time.sleep(.02)
        else:
            raise RuntimeError("no concurrent peer")
    if mode == "crash":
        sys.exit(9)
    if mode == "orphan":
        os.kill(os.getppid(), signal.SIGKILL)
    if mode == "outside":
        Path("other").write_text("extra")
    if key == "dependent":
        assert Path("src/second").exists() and Path("src/note").read_text() == "good"
    value = "bad" if mode == "repair" and not row.get("feedback") else "good"
    if mode == "fail":
        value = row["request"]
    if mode == "red" and not row.get("feedback"):
        value = "red"
    Path(row["paths"][0]).write_text(value)
elif kind == "qa":
    if mode == "stale":
        result["version"] = "0"*40
    if mode == "edit":
        Path("rogue").touch()
    if Path("src/note").read_text() == "bad":
        result.update(decision="fix", summary="correct invoice")
    if mode == "veto" and key == "integrate":
        result.update(decision="fix", summary="conflict")
print(json.dumps(result))
'''


def step(key="first", after=None):
    return dict(id=key, after=after or [], task="Prepare line", accept="No duplicate rows",
                role="engineering", access="edit")


class Operations(ProgressFixture):
    # One worker call runs a whole chain of steps, not a single hook.
    command_timeout = 60
    agency = flow.AgencyFlow.agency
    case = flow.AgencyFlow.case
    change = flow.AgencyFlow.change
    open_case = flow.AgencyFlow.open_case
    approve = flow.AgencyFlow.approve

    def setUp(self):
        super().setUp()
        self.env.update(CODEX_THREAD_ID=self.chat, TEST_PRIVATE="do not pass")
        self.open_case()
        self.adapters = {}
        for role in ("engineer", "check", "qa"):
            path = self.temp / role
            path.write_text(ADAPTER + "\n# " + role)
            path.chmod(0o700)
            self.adapters[role] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.mode = self.temp / "mode"
        self.mode.write_text("ok")
        self.paths = {"first": ["src/note"]}

    def plan(self, steps=None, **options):
        plan = flow.sample_plan(automation=dict(paths=self.paths, adapters=self.adapters, interval=0) | options)
        plan.update(steps=steps or [step()], resources={"size": "complex"})
        return plan

    def command(self):
        flags = [v for k in self.adapters for v in ("--" + k, str(self.temp / k))]
        return [sys.executable, "-IB", str(TOOLS / "agency_worker.py"),
                "--approval", self.case()["approval"], *flags]

    def worker(self, mode=None, *options):
        if mode:
            self.mode.write_text(mode)
        return self.invoke(self.command() + list(options))

    def calls(self):
        return [json.loads(v) for v in (self.temp / "calls").read_text().splitlines()]

    def test_scoped_memory_brief_and_stale_selection(self):
        for note in ("use-kg", "other-note"):
            self.change("note", dict(kind="fact", text=note, source="observed"))
        plan = flow.sample_plan()
        plan.update(steps=[step()], memory={"first": [1]})
        self.approve(plan)
        summary = self.agency("context")["summary"]
        self.assertLessEqual(len(json.dumps(summary, ensure_ascii=False).encode()), 4096)
        self.assertEqual(summary["next"], ["first"])
        self.assertNotIn("other-note", str(summary))
        self.change("note", dict(kind="fact", text="use-pieces", source="verified", replaces=1))
        self.assertEqual(self.case()["queue"]["ready"], [])
        self.change("reserve", dict(id="first", client="codex"), error=True)

    def test_approved_context_only(self):
        for note in ("use-kg", "other-note"):
            self.change("note", dict(kind="fact", text=note, source="observed"))
        plan = flow.sample_plan()
        plan.update(steps=[step()], memory={"first": [1]})
        self.approve(plan)
        result = self.change("reserve", dict(id="first", client="codex"))
        msg = result["delivery"]["message"]
        self.assertIn("use-kg", msg)
        self.assertNotIn("other-note", msg)
        self.assertIn("plan-tdd", msg)
        self.assertLessEqual(len(msg.encode()), 6144)

    def test_checks_then_qa_defect_then_fresh_version_and_integrated_review(self):
        self.approve(self.plan())
        self.change("reserve", dict(id="first", client="codex"), error=True)
        result = self.worker("repair")
        self.assertEqual(result["state"], "candidate")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assertFalse(self.git("status", "--porcelain"))
        self.assertEqual(self.git("show", result["head"] + ":src/note"), "good")
        calls = self.calls()
        self.assertEqual([k for k, *_ in calls],
                         ["engineer", "check", "qa", "engineer", "check", "qa", "check", "qa"])
        self.assertNotEqual(calls[2][-1], calls[5][-1])
        self.assertEqual(calls[-1][-1], result["head"])
        self.assertEqual(self.case()["stage"], "build")
        self.change("technical", {"evidence": "manual"}, error=True)
        self.assertEqual(self.worker(), result)
        self.assertEqual(self.calls(), calls)

    def test_allowed_names_include_optional_new_files(self):
        self.paths["first"].append("src/optional.py")
        self.approve(self.plan())
        self.assertEqual(self.worker()["state"], "candidate")

    def test_tracked_deletion_and_unused_new_file(self):
        path = self.temp / "engineer"
        path.write_text(path.read_text().replace('Path(row["paths"][0]).write_text(value)',
                                                'Path(row["paths"][0]).write_text(value)\n    Path("src/remove").unlink()'))
        self.adapters["engineer"] = hashlib.sha256(path.read_bytes()).hexdigest()
        (self.src / "remove").write_text("obsolete")
        self.commit()
        self.paths["first"].extend(["src/remove", "src/optional.py"])
        self.approve(self.plan())
        result = self.worker()
        self.assertEqual(result["state"], "candidate")
        self.assertEqual(self.git("ls-tree", result["head"], "src/remove"), "")
        self.assertTrue((self.src / "remove").exists())

    def test_oversized_path_bundle_rejected_before_reserve(self):
        self.paths["first"] = ["src/" + "a"*248 + str(i) for i in range(64)]
        self.change("propose", self.plan(), error=True)
        self.assertFalse((self.temp / "calls").exists())

    def test_implicit_qa_title_is_validated_before_work(self):
        for size in (81, 80):
            self.ask("отмени внедрение " + self.case()["code"])
            self.agency("start", dict(project="demo", process="p"*size, space="t3-demo",
                                      next="Review title", due="2026-10-10", owner="lead"))
            if size > 80:
                self.change("propose", self.plan(), error=True)
                self.assertFalse((self.temp / "calls").exists())
            else:
                self.approve(self.plan())
                self.assertEqual(self.worker()["state"], "candidate")

    def test_parallel_disjoint_work_and_dependent_base(self):
        self.paths.update(second=["src/second"], dependent=["src/both"])
        self.approve(self.plan([step(), step("second"), step("dependent", ["first", "second"])]))
        result = self.worker("parallel")
        self.assertEqual(result["state"], "candidate")
        self.assertEqual(self.git("show", result["head"] + ":src/both"), "good")
        first, second, last = [c for c in self.calls() if c[0] == "engineer"]
        self.assertNotEqual(first[3], second[3])
        self.assertEqual(last[1], "dependent")
        self.assertNotEqual(first[-1], last[-1])

    def test_red_check_prevents_qa_until_repaired(self):
        self.approve(self.plan())
        self.assertEqual(self.worker("red")["state"], "candidate")
        self.assertEqual([c[0] for c in self.calls()][:5], ["engineer", "check", "engineer", "check", "qa"])

    def test_two_failures_stop_without_qa(self):
        self.approve(self.plan())
        result = self.worker("fail")
        self.assertEqual(result["reason"], "no_progress")
        self.assertEqual(len(self.calls()), 4)
        self.worker()
        self.assertEqual(len(self.calls()), 4)

    def test_bad_config_does_not_authorize_work(self):
        for opts in (dict(paths={"first": ["../other"]}), dict(paths={"first": [".vibe-private/a"]}),
                     dict(interval=True), dict(adapters={**self.adapters, "qa": self.adapters["engineer"]})):
            self.change("propose", self.plan(**opts), error=True)
        self.paths["second"] = ["src/note"]
        self.change("propose", self.plan([step(), step("second")]), error=True)
        self.change("propose", dict(self.plan(), new_ui=True), error=True)

    def test_lost_receipt_is_not_a_retry(self):
        self.approve(self.plan())
        result = self.worker("crash")
        self.assertEqual(result["reason"], "uncertain")
        self.assertEqual(self.worker("ok"), result)
        self.assertEqual(len(self.calls()), 1)
        self.change("propose", self.plan(), error=True)
        self.assertTrue(self.case()["queue"]["pending"])
        self.change("reconcile", dict(request=self.calls()[0][2], evidence="checked-copy"))
        self.assertEqual(self.worker()["state"], "blocked")
        self.assertEqual(len(self.calls()), 1)

    def test_frozen_adapters_and_origin(self):
        self.approve(self.plan())
        (self.temp / "qa").write_text("# changed")
        self.assertEqual(self.worker()["state"], "blocked")
        self.assertFalse((self.temp / "calls").exists())

    def test_waiting_build_reads_a_program_again_only_after_a_change(self):
        path = self.temp / "qa"
        args, config = argparse.Namespace(qa=str(path)), {"adapters": self.adapters}

        def check(times):
            for _ in range(times):
                agency_worker.validate_program(self.root, args, config, "qa")

        with patch.object(hashlib, "file_digest", wraps=hashlib.file_digest) as reads:
            check(2)
            self.assertEqual(reads.call_count, 2, "a file changed a moment ago is not remembered")
            with patch.object(time, "time_ns", return_value=path.stat().st_ctime_ns + 2 * 10**9):
                check(3)
            self.assertEqual(reads.call_count, 3)
            # The same size within the same clock step.
            path.write_bytes(path.read_bytes().replace(b"correct", b"CORRECT"))
            with self.assertRaises(ValueError):
                check(1)
        self.approve(self.plan())
        self.assertEqual(self.worker()["reason"], "verify_inputs")

    def test_programs_are_read_before_the_journal_is_locked(self):
        self.approve(self.plan())
        journal, = (self.home / ".local/state/vibecode-harness/agency").glob("*.json")
        real, reads = hashlib.file_digest, []

        def read(stream, name):
            with journal.with_name(journal.name + ".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # An error here means a waiting owner's phrase.
            reads.append(stream.name)
            return real(stream, name)

        later = time.time_ns() + 10**10
        with patch.object(hashlib, "file_digest", read), patch.object(time, "time_ns", lambda: later):
            result = self.run_cli(agency_worker, self.command()[3:], None)
        self.assertEqual(result["state"], "candidate")
        self.assertEqual(sorted(reads), sorted(str(self.temp / name) for name in self.adapters))

    def test_qa_wrong_version_does_not_finish(self):
        self.approve(self.plan())
        self.assertEqual(self.worker("stale")["state"], "blocked")
        self.assertFalse(self.case()["queue"]["completed"])

    def test_out_of_scope_and_review_edits_fail_closed(self):
        for mode in ("outside", "edit"):
            self.approve(self.plan())
            self.assertEqual(self.worker(mode)["state"], "blocked")
            self.assertFalse(self.case()["queue"]["completed"])
            for p in self.case()["queue"]["pending"]:
                self.change("reconcile", dict(request=p["request"], evidence="checked-copy"))

    def test_combined_qa_can_veto(self):
        self.approve(self.plan())
        self.assertEqual(self.worker("veto")["state"], "blocked")
        self.assertIsNone(self.case()["automation"].get("candidate"))

    def test_summary_retains_integrator_after_build(self):
        self.approve(self.plan())
        self.assertEqual(self.worker()["state"], "candidate")
        self.ask("отмени внедрение " + self.case()["code"])
        summary = self.case()["summary"]
        self.assertEqual((summary["done"], summary["total"]), (2, 2))

    def test_one_step_then_restart_and_event_checks(self):
        self.approve(self.plan(interval=60))
        self.assertEqual(self.worker("ok", "--once")["state"], "running")
        self.assertEqual(self.worker()["state"], "candidate")
        self.assertEqual(sum(r[0] == "engineer" for r in self.calls()), 1)
        n = len(self.calls())
        self.change("check-now", {"id": "test-1"})
        self.worker()
        self.change("check-now", {"id": "test-1"})
        self.worker()
        self.assertEqual(len(self.calls()), n+1)
        self.assertEqual(self.calls()[-1][0], "check")
        self.change("check-now", {"id": "test-2"})
        self.assertEqual(self.worker("fail")["state"], "blocked")

    def test_service_restarts_after_success_and_overdue_schedule_runs_once(self):
        self.approve(self.plan(interval=60))
        with subprocess.Popen(self.command() + ["--serve"], cwd=self.src, env=self.env,
                              stdout=subprocess.DEVNULL) as service:
            try:
                for _ in range(60):
                    if self.case()["automation"]["state"] == "candidate":
                        break
                    time.sleep(.025)
                self.assertIsNone(service.poll())
                self.assertEqual(self.case()["automation"]["state"], "candidate")
            finally:
                service.terminate()
        journal, = (self.home / ".local/state/vibecode-harness/agency").glob("*.json")
        data = json.loads(journal.read_text())
        data["cases"][-1]["automation"]["checked"] = 0
        journal.write_text(json.dumps(data))
        n = len(self.calls())
        self.assertEqual(self.worker()["checks"], 2)
        self.assertEqual(self.worker()["checks"], 2)
        self.assertEqual(len(self.calls()), n+1)

    def test_interruption_after_commit_and_concurrent_worker(self):
        self.approve(self.plan())
        self.mode.write_text("hang")
        command = self.command()
        with subprocess.Popen(command, cwd=self.src, env=self.env, stdout=subprocess.DEVNULL) as service:
            try:
                for _ in range(120):
                    if (self.temp / "calls").exists() and len(self.calls()) >= 2:
                        break
                    time.sleep(.03)
                self.assertEqual(self.calls()[-1][0], "check")
                self.assertNotEqual(self.calls()[-1][-1], self.base)
                other = subprocess.run(command, cwd=self.src, env=self.env, capture_output=True, timeout=5)
                self.assertNotEqual(other.returncode, 0)
            finally:
                service.kill()
        self.assertEqual(self.worker()["reason"], "uncertain")
        self.assertEqual(len(self.calls()), 2)

    def test_budget_and_reapproval_do_not_revive_old_command(self):
        plan = self.plan()
        plan["resources"]["attempts"] = 2
        self.approve(plan)
        command = self.command()
        self.assertEqual(self.worker("repair")["reason"], "budget")
        self.approve(plan)
        other = subprocess.run(command, cwd=self.src, env=self.env, capture_output=True, timeout=5)
        self.assertNotEqual(other.returncode, 0)
        self.assertEqual(len(self.calls()), 3)

    def test_uncommitted_source_is_not_silently_excluded(self):
        (self.src / "note").write_text("pending")
        self.approve(self.plan())
        self.assertEqual(self.worker()["state"], "blocked")
        self.assertFalse((self.temp / "calls").exists())

    def test_replaced_fact_in_automated_plan_requires_reapproval(self):
        self.change("note", dict(kind="fact", text="kg", source="sample"))
        self.approve(dict(self.plan(), memory={"first": [1]}))
        self.worker("ok", "--once")
        self.change("note", dict(kind="fact", text="pcs", source="sample", replaces=1))
        self.assertEqual(self.worker()["state"], "blocked")

    def test_completed_step_memory_is_checked_at_integration_and_after_candidate(self):
        self.change("note", dict(kind="fact", text="kg", source="sample"))
        for n in (1, 2):
            self.approve(dict(self.plan(), memory={"first": [n]}))
            self.worker("ok", "--once")
            self.worker(None, "--once")
            if n == 2:
                self.assertEqual(self.worker()["state"], "candidate")
            count = len(self.calls())
            self.change("note", dict(kind="fact", text="pcs", source="sample", replaces=n))
            self.assertEqual(self.case()["queue"]["ready"], [])
            self.assertEqual(self.case()["automation"]["state"], "blocked")
            self.assertEqual(self.worker()["state"], "blocked")
            self.assertEqual(len(self.calls()), count)

    def test_stale_manual_plan_blocks_technical_and_revokes_ready(self):
        self.change("note", dict(kind="fact", text="kg", source="sample"))
        for n in (1, 2):
            plan = dict(flow.sample_plan(), memory={"a": [n]},
                        steps=[dict(id="a", role="qa", task="Review", accept="OK")])
            self.approve(plan)
            job = self.change("reserve", dict(id="a", client="codex"))["delivery"]
            link = dict(id="a", request=job["clientRequestId"], space="t3-demo", thread="t", run="run"+str(n))
            self.change("dispatch", link)
            self.change("result", dict(link, status="completed", summary="done", evidence="ok"))
            if n == 2:
                reply = self.change("technical", dict(evidence="observed"))["reply"]
            self.change("note", dict(kind="fact", text="pcs", source="sample", replaces=n))
            if n == 2:
                self.ask(reply)
            self.assertEqual(self.case()["stage"], "build")
            self.change("technical", dict(evidence="observed"), error=True)

    def test_other_session_can_resume_archived_project_context(self):
        self.change("note", dict(kind="lesson", text="kg", source="sample"))
        self.ask("отмени внедрение " + self.case()["code"])
        self.env["CODEX_THREAD_ID"] = self.chat = "next"
        data = self.agency("context")
        self.assertEqual(data["summary"]["stage"], "cancelled")
        self.assertEqual(data["notes"][0]["text"], "kg")
        self.agency("status", error=True)

    def test_explicit_codex_bridge_uses_separate_sandboxes_and_accounts_usage(self):
        stub = self.temp / "codex-fixture"
        stub.write_text("""#!/usr/bin/env python3
import json,subprocess,sys
from pathlib import Path
args=sys.argv[1:]
if args[0]=="--sandbox":
    assert args[2:4]==["sandbox","--"]
    sys.exit(subprocess.call(args[4:]))
with (Path(__file__).parent/"effort").open("a") as out:
    print(args[args.index("-c")+1],file=out)
assert args[0]=="exec" and args[-1]=="-" and "--no-subagents" in args
assert "--ephemeral" in args and "--json" in args and "--trust" not in args
assert "decision" in Path(args[args.index("--output-schema")+1]).read_text()
job=json.loads(sys.stdin.read().splitlines()[-1])
mode=args[args.index("--sandbox")+1]
assert mode==("read-only" if job["role"]=="qa" else "workspace-write")
if mode=="workspace-write":
    Path("src/note").write_text("good")
answer=dict(decision="ready",summary="reviewed",version=job["version"],request=job["request"])
print(json.dumps(dict(type="item.completed",item=dict(type="agent_message",text=json.dumps(answer)))))
print(json.dumps(dict(type="turn.completed",usage=dict(input_tokens=350,output_tokens=15,cached_input_tokens=300))))
""")
        stub.chmod(0o700)
        digest = hashlib.sha256(stub.read_bytes()).hexdigest()
        plan = self.plan(adapters={"codex": digest, "check": self.adapters["check"]})
        reply = self.change("propose", plan)["reply"]
        self.run_handler(["python3", "-B", str(HOOKS / "session-guard.py")], dict(
            hook_event_name="UserPromptSubmit", session_id=self.chat, cwd=str(self.root), prompt=reply))
        self.assertEqual(self.case()["stage"], "build")
        flags = self.command()[:5] + ["--codex", str(stub), "--check", str(self.temp / "check")]
        self.assertEqual(self.invoke(flags)["state"], "candidate")
        levels = (self.temp / "effort").read_text().splitlines()
        assert levels == ['model_reasoning_effort="high"'] * 3, "profile-all-roles"
        # The isolated assertion runner copies the harness sources without Git metadata.
        self.env["VIBECODE_VERIFY_NON_GIT"] = "1"
        board = self.agency("board", cwd=ROOT)["items"][0]
        self.assertEqual(board["cost"]["tokens"], 3 * 365)
        self.assertEqual(board["cost"]["unpriced"], 3)
        self.assertIsNone(board["cost"]["usd_micros"])
