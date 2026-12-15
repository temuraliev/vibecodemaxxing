"""One engagement through public commands and the native hook contracts. Synthetic data only."""
from contextlib import chdir, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
import runpy
import subprocess
import sys
from unittest.mock import patch

from test_progress import ProgressFixture, ROOT, HOOKS, progress

CLI = HOOKS.parent / "tools/agency.py"


def sample_plan(**extra):
    return dict(scope="Черновик без проводки", exclude="Запись в учёт", fallback="Ручная проверка",
                quality="Без дублей и роста доли ошибок", protocol="Хронометраж с учётом исправлений",
                method="active-v1", cohort="simple", target_seconds=180, min_cases=10,
                new_ui=False, steps=[], **extra)


def period(after=False):
    return dict(project="demo", process="invoice", method="active-v1", cohort="simple",
                cases=10, seconds=1500 if after else 3000, errors=1, duplicates=0,
                start="2026-10-19" if after else "2026-10-05",
                end="2026-10-25" if after else "2026-10-11", source="log-b" if after else "log-a")


class AgencyFlow(ProgressFixture):
    def agency(self, command, payload=None, *, revision=None, error=False, cwd=None):
        env = self.env.copy()
        args = [sys.executable, "-IB", str(CLI), command]
        if self.codex:
            env["CODEX_THREAD_ID"] = self.chat
        else:
            actor = progress.session(dict(hookEventName="PreInvocation", conversationId=self.chat), self.root)
            args.extend(["--session", actor])
        if revision is not None:
            args.extend(["--revision", str(revision)])
        out, err = StringIO(), StringIO()
        with (chdir(cwd or self.src), patch.dict(os.environ, env, clear=True), patch.object(sys, "argv", args[2:]),
              patch.object(sys, "stdin", StringIO(json.dumps(payload or {}))), patch.object(sys, "path", sys.path[:]),
              redirect_stdout(out), redirect_stderr(err)):
            try:
                runpy.run_path(str(CLI), run_name="__main__")
            except SystemExit as result:
                self.assertEqual(result.code, 2 if error else 0, (command, err.getvalue()))
            else:
                self.assertFalse(error, (command, out.getvalue()))
        if error:
            self.assertNotIn("private-example", err.getvalue() + out.getvalue())
            self.assertFalse(out.getvalue())
        else:
            return json.loads(out.getvalue())

    def case(self):
        return self.agency("status")

    def change(self, action, payload, **kw):
        return self.agency(action, payload, revision=self.case()["revision"], **kw)

    def open_case(self):
        return self.agency("start", dict(project="demo", process="invoice", space="t3-demo",
                                          next="Уточнить замер", due="2026-10-10", owner="lead"))

    def approve(self, plan=None):
        result = self.change("propose", plan or sample_plan())
        self.ask(result["reply"])
        self.assertEqual(self.case()["stage"], "build")

    def test_control_without_a_technical_card_and_revised_plan(self):
        for codex in (True, False):
            self.client(codex)
            self.ask("Давай обсудим автоматизацию накладных")
            self.assertFalse(self.write())
            self.open_case()
            self.assertTrue(self.write())
            self.assertTrue(self.bash("touch other"))
            self.assertFalse(self.bash("git status"))
            plan = sample_plan()
            first = self.change("propose", plan)["reply"]
            self.ask("Пример «" + first + "»")
            self.assertTrue(self.write())
            self.chat = "neighbour"
            self.ask(first)
            self.assertFalse(self.write())
            self.chat = "one"
            plan["target_seconds"] = 175
            second = self.change("propose", plan)["reply"]
            self.assertNotEqual(second, first)
            self.ask(first)
            self.assertTrue(self.write())
            self.ask(second)
            self.assertFalse(self.write())
            self.ask(second)
            self.assertEqual(self.case()["stage"], "build")
            self.start("Сделай новый экран корзины")
            self.assertTrue(self.write(), "technical choice remains mandatory")

    def test_missing_measurement_and_stale_updates_do_not_advance(self):
        self.open_case()
        self.change("propose", dict(scope_ref="private-example", measure_ref="yes"), error=True)
        plan = sample_plan()
        for missing in ("scope", "protocol", "fallback", "quality"):
            self.change("propose", {**plan, missing: ""}, error=True)
        rev = self.case()["revision"]
        self.change("propose", plan)
        self.agency("propose", plan, revision=rev, error=True)
        self.assertTrue(self.write())

    def test_operator_and_effect_are_separate_and_tied_to_approved_dimensions(self):
        self.open_case()
        self.approve()
        self.change("operator", {"evidence": "receipt"}, error=True)
        ready = self.change("technical", {"evidence": "demo-checked"})
        self.assertTrue(self.write())
        self.ask(ready["reply"])
        self.assertEqual(self.case()["stage"], "pilot")
        self.change("operator", {"evidence": "employee-tested-recovery"})
        data = {"before": period(), "after": period(True)}
        for key in ("project", "process", "method", "cohort"):
            alien = {name: {**part, key: "another"} for name, part in data.items()}
            previous = self.case()
            self.change("measure", alien, error=True)
            self.assertEqual(previous, self.case())
        self.change("measure", {**data, "min_cases": 1}, error=True)
        self.change("measure", dict(data, before=None))
        self.assertEqual(self.case()["stage"], "measurement")
        result = self.change("measure", data)
        self.assertEqual(result["effect"]["status"], "observed_target_met")
        self.assertEqual(result["stage"], "assessed")
        self.ask(result["reply"])
        self.assertEqual(self.case()["stage"], "closed")
        self.assertFalse(self.write())

    def test_reserved_writer_survives_lost_response_and_result_is_bound(self):
        self.open_case()
        steps = [dict(id=k, role=r, access=a, task="Разбери ввод", accept="Без дублей", after=depends)
                 for k, r, a, depends in (("pilot", "engineering", "edit", []),
                                          ("qa", "qa", "read", ["pilot"]),
                                          ("second", "debug", "edit", []))]
        self.change("propose", dict(sample_plan(), steps=steps))
        job = dict(id="pilot", client="codex")
        self.change("reserve", job, error=True)
        self.ask(self.case()["reply"])
        first = self.change("reserve", job)["delivery"]
        self.assertIn("$plan-tdd", first["message"])
        self.assertNotIn("protocol", first["message"])
        self.assertEqual(self.change("reserve", job)["delivery"], first)
        self.assertEqual(self.case()["queue"]["ready"], [])
        self.change("reserve", dict(job, id="second"), error=True)
        self.change("propose", sample_plan(), error=True)
        link = dict(id="pilot", request=first["clientRequestId"], space="t3-demo", thread="thread-A", run="run-1")
        self.change("dispatch", dict(link, space="other"), error=True)
        self.change("dispatch", link)
        self.change("dispatch", dict(link, thread="thread-B"), error=True)
        result = dict(link, status="completed", summary="Сценарий проверен", evidence="receipt-v1")
        self.change("result", dict(result, run="other"), error=True)
        self.change("result", dict(result, status="waiting"), error=True)
        later = "run:thread:mcp%3Aexample:ordinal:2"
        self.change("continue-run", dict(link, previous="run-1", run=later))
        self.change("result", result, error=True)
        self.change("continue-run", dict(link, previous=later), error=True)
        result["run"] = later
        current = self.case()["revision"]
        self.chat = "neighbour"
        self.agency("result", result, revision=current, error=True)
        self.chat = "one"
        self.change("result", result)
        self.assertEqual(self.case()["queue"]["ready"], ["qa", "second"])
        self.change("result", result, error=True)
        self.change("technical", dict(evidence="fake"), error=True)

    def test_failed_assignment_retries_with_new_key_and_rejects_late_events(self):
        self.open_case()
        step = dict(id="inspect", role="qa", task="Проверить", accept="Есть доказательство")
        self.approve(dict(sample_plan(), steps=[step]))
        job = dict(id="inspect", client="antigravity")
        first = self.change("reserve", job)["delivery"]
        self.assertIn("/diff-review", first["message"])
        link = dict(id="inspect", request=first["clientRequestId"], space="t3-demo", thread="one", run="first")
        self.change("dispatch", link)
        self.change("result", dict(link, status="failed", summary="Сбой", evidence="failed-1"))
        self.assertEqual(self.case()["queue"]["ready"], [])
        self.change("reserve", job, error=True)
        self.change("propose", sample_plan(), error=True)
        self.chat = "resume"
        self.ask(self.agency("recover")["reply"])
        failure = self.case()["queue"]["failures"]["inspect"]
        self.assertEqual({k: failure[k] for k in link}, link)
        self.assertEqual((failure["summary"], failure["evidence"]), ("Сбой", "failed-1"))
        resolution = dict(id="inspect", request=link["request"], evidence="Проверены изменения и причина сбоя")
        self.change("resolve", dict(resolution, request="other"), error=True)
        self.change("resolve", resolution)
        self.change("resolve", resolution, error=True)
        self.assertEqual(self.case()["queue"]["ready"], ["inspect"])
        second = self.change("reserve", job)["delivery"]
        self.assertNotEqual(first["clientRequestId"], second["clientRequestId"])
        self.change("dispatch", link, error=True)

    def other_project(self):
        other = self.temp / "other"
        other.mkdir()
        subprocess.run(["git", "init", "-q"], env=self.env, cwd=other, check=True)
        return other

    def test_decisions_survive_transfer_without_other_clients_or_old_writers(self):
        self.open_case()
        self.approve()
        note = dict(kind="decision", text="private-example", source="call-1")
        self.change("note", note)
        other = self.other_project()
        self.agency("context", cwd=other, error=True)
        self.agency("start", dict(project="other", process="invoice", space="t3-b", owner="editor",
                                   due="2026-10-11", next="Демо"), cwd=other)
        self.assertNotIn("private-example", str(self.agency("context", cwd=other)))
        self.chat = "new"
        resume = self.agency("recover")["reply"]
        self.ask("Пример «" + resume + "»")
        self.agency("status", error=True)
        self.ask(resume)
        context = self.agency("context")
        self.assertEqual(context["notes"][0]["text"], "private-example")
        self.change("note", dict(note, text="Заменено", source="call-2", replaces=1))
        self.assertEqual([n["text"] for n in self.agency("context")["notes"]], ["Заменено"])
        self.change("note", dict(note, replaces=1), error=True)
        self.change("note", dict(note, text=".vibe-private/index.md"), error=True)
        self.change("note", dict(note, transcript="private-example"), error=True)
        self.assertFalse(self.write())
        self.chat = "one"
        self.assertTrue(self.write())
        self.agency("status", error=True)
        self.assertFalse(any(self.root.rglob("*agency*.json")))

    def test_interrupted_journal_is_preserved_and_no_symlink_is_followed(self):
        self.open_case()
        folder = self.home / ".local/state/vibecode-harness/agency"
        path, = folder.glob("*.json")
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        raw = path.read_bytes()
        path.write_text("{")
        self.assertTrue(self.write())
        self.agency("status", error=True)
        self.assertEqual(path.read_text(), "{")
        path.unlink()
        elsewhere = self.temp / "moved"
        elsewhere.write_bytes(raw)
        path.symlink_to(elsewhere)
        self.agency("status", error=True)
        self.assertEqual(elsewhere.read_bytes(), raw)

    def test_owner_board_excludes_client_notes_and_tracks_deadlines(self):
        self.open_case()
        self.change("note", dict(kind="fact", text="private-example", source="call-secret"))
        self.change("follow-up", dict(owner="staff", next="Проверить накладную", due="2000-01-02"))
        self.change("promise", dict(owner="manager", next="Передать инструкцию", due="2000-01-01"))
        self.agency("board", error=True)
        other = self.other_project()
        self.agency("start", dict(project="other", process="repair", space="t3-b", owner="editor",
                                   due="2099-12-01", next="Проверка"), cwd=other)
        board = self.agency("board", cwd=ROOT)
        for word in ("private-example", "call-secret", "t3-b", self.case()["code"], str(self.root)):
            self.assertNotIn(word, str(board))
        self.assertEqual([x["project"] for x in board["items"]], ["demo", "other"])
        first, second = board["items"]
        self.assertEqual(first["deadline"], "overdue")
        self.assertEqual(first["next"], "Передать инструкцию")
        self.assertEqual(second["deadline"], "upcoming")
        self.change("settle", dict(id=1, evidence="receipt"))
        self.assertEqual(self.agency("board", cwd=ROOT)["items"][0]["next"], "Проверить накладную")
        folder = self.home / ".local/state/vibecode-harness/agency"
        broken = folder / ("f" * 64 + ".json")
        broken.write_text("{")
        snapshot = self.agency("board", cwd=ROOT)
        self.assertEqual(snapshot["unavailable"], 1)
        self.assertEqual(len(snapshot["items"]), 2)
        self.assertEqual(broken.read_text(), "{")

    def test_revision_and_unconfirmed_delivery_recovery(self):
        self.open_case()
        step = dict(id="verify", role="qa", task="Проверить", accept="Есть доказательство")
        self.approve(dict(sample_plan(), steps=[step]))
        job = dict(id="verify", client="codex")
        rev = self.case()["revision"]
        cmd = [sys.executable, "-IB", str(CLI), "reserve", "--revision", str(rev), "--data", json.dumps(job)]
        env = dict(self.env, CODEX_THREAD_ID=self.chat)
        workers = [subprocess.Popen(cmd, cwd=self.src, env=env, text=True, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE) for _ in range(2)]
        for worker in workers:
            worker.communicate(timeout=30)
        self.assertEqual(sorted(p.returncode for p in workers), [0, 2])
        job_info, = self.case()["queue"]["pending"]
        self.ask("Пример «" + job_info["withdraw"] + "»")
        self.assertEqual(self.case()["queue"]["ready"], [])
        self.ask(job_info["withdraw"])
        self.assertEqual(self.case()["queue"]["ready"], ["verify"])
        second = self.change("reserve", job)["delivery"]
        self.ask(job_info["withdraw"])
        self.assertNotEqual(second["clientRequestId"], job_info["request"])
        self.assertEqual(self.case()["queue"]["ready"], [])

    def test_other_metrics_require_observations_and_never_report_automatic_success(self):
        self.open_case()
        plan = sample_plan()
        del plan["target_seconds"]
        plan["indicator"] = "Доля обращений с подтверждённой бронью"
        plan["target"] = "Не менее половины обращений"
        self.approve(plan)
        self.ask(self.change("technical", {"evidence": "manual-test"})["reply"])
        self.change("operator", {"evidence": "check"})
        self.change("measure", dict(before=period(), after=period(True)), error=True)
        record = dict(project="demo", process="invoice", method="active-v1", cohort="simple",
                      before="4 из 10", after="6 из 10", source="register", limits="Праздники")
        self.change("measure", dict(record, project="other"), error=True)
        self.assertEqual(self.change("measure", record)["effect"]["status"], "manual_review")

    def test_stale_pilot_and_unchangeable_baseline(self):
        self.open_case()
        self.approve(dict(sample_plan(), baseline=period()))
        ready = self.change("technical", {"evidence": "check"})
        original = (self.src / "note").read_text()
        (self.src / "note").write_text("different")
        self.ask(ready["reply"])
        self.assertEqual(self.case()["stage"], "build")
        self.change("technical", {"evidence": "fake"}, error=True)
        (self.src / "note").write_text(original)
        self.ask(self.change("technical", {"evidence": "check"})["reply"])
        self.change("operator", {"evidence": "check"})
        self.change("measure", dict(before=dict(period(), seconds=5020), after=period(True)), error=True)
        result = self.change("measure", dict(before=None, after=dict(period(True), duplicates=1)))
        self.assertEqual(result["effect"]["status"], "target_missed")
        self.assertFalse(result["authorizes_actions"])

    def test_hook_accepts_only_the_literal_client_command_before_approval(self):
        self.open_case()
        data = json.dumps(sample_plan(), ensure_ascii=False)
        command = f"python3 -IB {CLI} propose --revision 1 --data '{data}'"
        self.assertFalse(self.bash(command))
        self.assertTrue(self.bash(command + " && touch fake"))
        self.assertTrue(self.bash(f"python3 -IB {CLI} status --session " + "1" * 64))
        self.assertTrue(self.bash(f"python3 -IB {CLI} propose --data '{{}}' ; touch fake"))

    def test_explicit_intake_stops_edits_before_cli_start_in_both_clients(self):
        for codex in (True, False):
            self.client(codex)
            for msg in ("Обсудим внедрение", "Пример «Начни внедрение»", "Начни внедрение?"):
                self.ask(msg)
                self.assertFalse(self.write())
            self.ask("Начни внедрение")
            self.assertTrue(self.write())
            self.assertTrue(self.bash("touch other"))
            self.assertFalse(self.bash(f"python3 -IB {CLI} start --data '{{}}'"))
            self.assertEqual(self.case()["stage"], "setup")
            self.open_case()
            self.assertEqual(self.case()["stage"], "discovery")

    def test_only_real_workflow_choice_releases_prototype(self):
        self.open_case()
        step = dict(id="screen", role="design", access="edit", task="Собрать", accept="Один экран")
        self.approve(dict(sample_plan(), steps=[step], new_ui=True))
        self.start("Сделай новый экран корзины")
        self.options()
        self.change("workflow", dict(workflow=self.task))
        self.assertFalse(self.case()["queue"]["ready"])
        self.ask("Берём второй")
        self.assertEqual(self.case()["queue"]["ready"], ["screen"])
        self.change("technical", dict(evidence=self.task), error=True)

    def test_journal_commands_and_technical_guard_together(self):
        for codex in (True, False):
            self.client(codex)
            self.open_case()
            step = dict(id="screen", role="design", access="edit", task="Собрать", accept="Один экран")
            self.approve(dict(sample_plan(), steps=[step], new_ui=True))
            self.start()
            self.options()
            actor = progress.session(dict(hookEventName="PreInvocation", conversationId=self.chat), self.root)
            session = "" if codex else " --session " + actor
            def allowed(command, payload):
                literal = (f"python3 -IB {CLI} {command}{session} --revision {self.case()['revision']} "
                           f"--data '{json.dumps(payload)}'")
                self.assertFalse(self.bash(literal), command)
                self.assertTrue(self.bash(literal + " && touch fake"))
                return self.change(command, payload)

            self.assertFalse(self.bash(f"python3 -IB {CLI} status{session}"))
            allowed("workflow", dict(workflow=self.task))
            self.assertTrue(self.write())
            self.assertEqual(self.case()["queue"]["ready"], [])
            self.ask("Берём второй")
            job = allowed("reserve", dict(id="screen", client="codex" if codex else "antigravity"))
            link = dict(id="screen", request=job["delivery"]["clientRequestId"],
                        space="t3-demo", thread="thread-A", run="run-1")
            allowed("dispatch", link)
            allowed("result", dict(link, status="completed", summary="Прототип", evidence="receipt"))
            self.assertTrue(self.write("src/Other.html"))
            self.assertFalse(self.write())

    def test_foreign_antigravity_key_cannot_be_used_in_neighbour_chat(self):
        self.client(False)
        self.open_case()
        actor = progress.session(dict(hookEventName="PreInvocation", conversationId=self.chat), self.root)
        status = f"python3 -IB {CLI} context --session {actor}"
        self.assertFalse(self.bash(status))
        self.approve()
        change = f"python3 -IB {CLI} technical --session {actor} --revision {self.case()['revision']} --data '{{}}'"
        self.chat = "neighbour"
        self.assertTrue(self.bash(status))
        self.assertTrue(self.bash(status.replace("--session ", "--session=")))
        self.assertTrue(self.bash(change))
        self.assertFalse(self.write())

    def test_ui_proof_must_be_current_even_for_a_reserved_delivery(self):
        self.open_case()
        step = dict(id="build", role="engineering", access="edit", task="Собрать", accept="Проверить")
        self.approve(dict(sample_plan(), steps=[step], new_ui=True))
        self.start()
        self.options()
        self.ask("Берём второй")
        self.screen.write_text("demo")
        snapshot = self.mark("status")["snapshot"]
        self.view("mobile", snapshot)
        self.view("desktop", snapshot)
        self.ask("Утверждаю эталон")
        self.change("workflow", dict(workflow=self.task))
        job = dict(id="build", client="codex")
        self.assertEqual(self.case()["queue"]["ready"], ["build"])
        (self.src / "note").write_text("unrelated")
        self.assertTrue(self.case()["queue"].get("reconcile"))
        self.change("reserve", job, error=True)
        (self.src / "note").write_text("initial")
        request = self.change("reserve", job)["delivery"]["clientRequestId"]
        (self.src / "note").write_text("changed again")
        self.change("reserve", job, error=True)
        self.assertEqual(self.case()["queue"]["pending"][0]["request"], request)

    def test_from_approved_plan_through_real_technical_completion_to_pilot(self):
        self.ask("Начни внедрение")
        self.open_case()
        self.approve(dict(sample_plan(), baseline=period()))
        self.start("Измени расчёт скидки")
        self.approve_spec("spec")
        (self.src / "price.py").write_text("price = 2")
        self.end_turn()
        proof = dict(evidence=self.task)
        self.change("technical", proof, error=True)
        self.submit(self.receipt(self.base, "decision", task=self.task))
        self.assertEqual(self.mark("finish")["step"], "done")
        self.assertEqual(self.case()["stage"], "build")
        ready = self.change("technical", proof)
        self.ask(ready["reply"])
        self.assertEqual(self.case()["stage"], "pilot")
        self.change("operator", dict(evidence="staff-recovery"))
        actual = self.change("measure", dict(before=None, after=period(True)))
        self.ask(actual["reply"])
        self.assertEqual(self.case()["stage"], "closed")
        self.assertEqual(self.agency("board", cwd=ROOT)["items"][0]["stage"], "closed")

    def test_cancellation_requires_current_reply_and_no_unresolved_dispatch(self):
        self.open_case()
        step = dict(id="check", role="qa", task="Проверить", accept="Есть результат")
        self.approve(dict(sample_plan(), steps=[step]))
        self.change("reserve", dict(id="check", client="codex"))
        reply = "отмени внедрение " + self.case()["code"]
        self.ask(reply)
        self.assertEqual(self.case()["stage"], "build")
        self.ask(self.case()["queue"]["pending"][0]["withdraw"])
        self.ask("Пример «" + reply + "»")
        self.assertEqual(self.case()["stage"], "build")
        self.ask(reply)
        self.assertEqual(self.case()["stage"], "cancelled")
        self.assertFalse(self.write())
        self.open_case()
        self.ask(reply)
        self.assertEqual(self.case()["stage"], "discovery")
