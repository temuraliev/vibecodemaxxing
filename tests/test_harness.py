import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "plugins/vibecode-harness/hooks"
CATALOG = ROOT / ".agents/skills/vibecode-harness"

sys.path.insert(0, str(HOOKS))
import quality
import verification


class ProjectFixture(unittest.TestCase):
    command_timeout = 10

    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="vibe test ")
        self.addCleanup(work.cleanup)
        self.temp = Path(work.name)
        self.root = self.temp / "repo"
        self.src = self.root / "src"
        self.src.mkdir(parents=True)
        self.env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("GIT_", "VIBECODE_"))
        }
        self.env.update(
            PATH=str(self.temp) + os.pathsep + os.environ["PATH"],
            VIBECODE_VERIFY_STATE_FILE=str(self.temp / "verify.json"),
            VIBECODE_TURN_STATE_FILE=str(self.temp / "turn.json"),
            VIBECODE_QUALITY_STATE_FILE=str(self.temp / "quality.json"),
            VIBECODE_SESSION_STATE_FILE=str(self.temp / "session.json"),
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
        )
        self.git("init", "-q")
        self.git("config", "user.name", "Harness Test")
        self.git("config", "user.email", "test@example.com")
        self.event = {
            "cwd": str(self.src),
            "conversationId": "test",
            "terminationReason": "NO_TOOL_CALL",
        }

    def git(self, *args):
        return subprocess.check_output(
            ["git", *args], cwd=self.root, env=self.env, text=True
        ).strip()

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def invoke(self, command, event=None, code=0):
        proc = subprocess.run(
            command,
            cwd=self.src,
            env=self.env,
            input=json.dumps(event),
            text=True,
            capture_output=True,
            check=False,
            timeout=self.command_timeout,
        )
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def run_cli(self, module, args, code):
        # Each suite runs in its own worker. Reuse imports, but run the complete
        # parser and CLI for each invocation, with the fixture's cwd and environment.
        argv = [module.__file__, *map(str, args)]
        if "--timeout" in args:
            return self.invoke([sys.executable, "-B", *argv], code=code)

        def too_slow(*_):
            self.fail(f"{argv[0]} exceeded the {self.command_timeout}-second test budget")

        with (chdir(self.src), patch.dict(os.environ, self.env, clear=True),
              patch.object(sys, "argv", argv), patch.object(sys, "stdin", io.StringIO("null")),
              redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err):
            watchdog = hasattr(signal, "SIGALRM") and not signal.getitimer(signal.ITIMER_REAL)[0]
            if watchdog:
                previous = signal.signal(signal.SIGALRM, too_slow)
                signal.alarm(self.command_timeout)
            try:
                status = module.main()
            except SystemExit as exc:
                status = exc.code
            finally:
                if watchdog:
                    signal.alarm(0)
                    signal.signal(signal.SIGALRM, previous)
        self.assertEqual(status, code, out.getvalue() + err.getvalue())
        return json.loads(out.getvalue())

    def check(self, *args, code=0):
        return self.run_cli(verification, args, code)

    def stop(self, **fields):
        return self.invoke(
            [sys.executable, "-B", HOOKS / "verify-on-stop.py"], {**self.event, **fields}
        )

    def prompt(self, **fields):
        return self.invoke(
            [sys.executable, "-B", HOOKS / "session-guard.py"],
            {**self.event, "hookEventName": "PreInvocation", **fields},
        )

    def quality(self, *args, code=0):
        return self.run_cli(quality, args, code)

    def receipt(self, base, key="peer", *, task="demo", previous=None, ui=False, independent=True):
        """Synthetic decisions for a disposable repository, never a project review."""
        import hashlib
        from test_visual import png

        scope = self.check("--scope", "--base", base)
        screens = []
        if ui:
            for device, width in (("mobile", 390), ("desktop", 1280)):
                raw = png(bytes(width))
                name = device + ".png"
                (self.temp / name).write_bytes(raw)
                screens.append(dict(screen="cart", device=device, action="add", expected="one",
                                    observed="one", shot=name, sha256=hashlib.sha256(raw).hexdigest()))
        return dict(id=key, previous=previous, task=task, author="implementer",
                    reviewer="tester" if independent else "implementer",
                    target=scope["review_target"], verdict="ready", findings=[], ui=screens, gaps=[],
                    tests={case: dict(status="verified", caught=f"wrong-{i}", passed=f"valid-{i}")
                           for i, case in enumerate(scope["test_changes"])})

    def submit(self, receipt, *, code=0):
        path = self.temp / "review.json"
        path.write_text(json.dumps(receipt))
        return self.quality("review", str(path), "--base", receipt["target"]["base"], code=code)

    def captured(self, *args, **kwargs):
        """Stub the trusted collector only in disposable gate tests. Real runs live in
        test_collected and collected_integration. No browser startup in Stop.
        """
        import hashlib
        from test_visual import png

        def sha(data):
            return hashlib.sha256(data).hexdigest()

        row = self.receipt(*args, **kwargs)
        task, key = row["task"], row["id"]
        tests = {}
        for group in row["tests"]:
            if not (self.root / group.rsplit(":", 1)[0]).exists():
                row["tests"][group] = dict(status="retired", decision="user", reason="removed")
            else:
                tests[group] = dict(status="detected", source_sha256="1"*64, mutant_sha256="2"*64,
                                    test_sha256="3"*64,
                                    runs=dict(baseline="passed", mutant="assertion", control="passed"))
        if not (tests or row["ui"]):
            return row
        ledger = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
        state = json.loads(ledger.read_text()) if ledger.exists() else {}
        review = {k: row[k] for k in ("id", "task", "target", "previous")}
        events = state.get("tasks", {}).get(task, {}).get("events", [])
        review["returns"] = sum(e["result"] in ("returned", "escaped") for e in events)
        run = sha(key.encode())
        self.materials = self.temp / "quality.json.evidence" / run
        self.materials.mkdir(parents=True, exist_ok=True)
        images = []
        for step, (width, height) in zip(row["ui"], ((390, 844), (1280, 800))):
            raw = png(bytes(width), height=height)
            (self.materials / step["shot"]).write_bytes(raw)
            step["sha256"] = sha(raw)
            images.append(dict(step, before="zero"))
            step.update(expected=sha(b"one"), observed=sha(b"one"))
        payload = json.dumps(dict(run=run, review=review, plan_sha256="0"*64, tests=tests, ui=images)).encode()
        (self.materials / "manifest.json").write_bytes(payload)
        row["capture_sha256"] = sha(payload)
        state.setdefault("captures", {})[task] = dict(review=key, target=row["target"], run=run,
                                                      sha256=sha(payload), ui=bool(images))
        ledger.write_text(json.dumps(state))
        for group in tests:
            ref = (sha(payload) + ":" + group).encode()
            row["tests"][group].update(caught=sha(ref + b":mutant"), passed=sha(ref + b":control"))
        return row

    def peer_review(self, base, head, *, ui=False):
        key = "review-" + head
        previous = getattr(self, "_last_peer", None)
        if key != previous:
            self.submit(self.captured(base, key, previous=previous, ui=ui))
            self._last_peer = key
        return key

    def script(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def package(self, *scripts):
        data = {"scripts": {name: "local fixture" for name in scripts}}
        (self.root / "package.json").write_text(json.dumps(data))
        self.script(self.temp / "npm", 'echo "$*" >> ran')


class Project(ProjectFixture):
    def test_chat_does_not_verify_preexisting_changes(self):
        self.script(self.root / "scripts/verify.sh", "echo run >> .git/count")
        self.commit()
        file = self.src / "draft.py"
        file.write_text("before")
        self.prompt()
        self.assertEqual(self.stop()["status"], "skipped")
        start = {"session_id": "codex", "hook_event_name": "UserPromptSubmit"}
        end = {**start, "hook_event_name": "Stop"}
        self.prompt(**start)
        self.assertIn("[skipped]", self.stop(**end)["systemMessage"])
        self.prompt(**start)
        file.write_text("edited")
        self.assertIn("[passed]", self.stop(**end)["systemMessage"])
        self.prompt(**start)
        self.assertIn("[skipped]", self.stop(**end)["systemMessage"])
        self.prompt()
        file.write_text("change")
        self.assertEqual(self.stop()["status"], "passed")
        self.assertEqual((self.root / ".git/count").read_text().splitlines(), ["run", "run"])

    def test_turn_includes_committed_changes_and_failed_retry(self):
        self.script(self.root / "scripts/verify.sh", "exit 1")
        self.commit()
        self.prompt()
        (self.src / "new.py").write_text("v=1")
        self.commit()
        self.assertEqual(self.stop()["status"], "failed")
        self.assertEqual(self.stop(continuationActive=True)["status"], "failed")
        self.script(self.root / "scripts/verify.sh", "exit 0")
        self.assertEqual(self.stop(continuationActive=True)["status"], "passed")

    def test_prompt_state_is_scoped_and_explicit_base_wins(self):
        self.script(self.root / "scripts/verify.sh", "exit 0")
        base = self.commit()
        (self.src / "dirty.py").touch()
        self.prompt()
        self.assertEqual(self.stop(conversationId="different")["status"], "passed")
        self.env["VIBECODE_VERIFY_BASE"] = base
        self.assertEqual(self.stop()["status"], "passed")

    def test_stop_only_host_reuses_only_a_success_in_this_session(self):
        self.script(self.root / "scripts/verify.sh", "exit 0")
        self.assertEqual(self.stop()["status"], "passed")
        self.assertEqual(self.stop()["status"], "skipped")
        self.script(self.root / "scripts/verify.sh", "exit 1")
        self.assertEqual(self.stop()["status"], "failed")
        self.assertEqual(self.stop()["status"], "failed")

    def test_bot_and_menu_checks_are_distinct(self):
        self.package("check", "test")
        bot = self.root / "bots/iiko-bufet"
        (bot / "tests").mkdir(parents=True)
        (bot / "tests/test_e2e.py").touch()
        self.script(bot / ".venv/bin/python", 'echo "$PWD $*" >> ../../.git/bot')
        self.commit()
        (bot / "bot.py").touch()
        bot_only = self.check()
        self.assertEqual(len(bot_only["checks"]), 1)
        self.assertIn("unittest discover -s tests", (self.root / ".git/bot").read_text())
        self.assertFalse((self.root / "ran").exists())
        (self.root / "menu.js").touch()
        self.assertEqual(len(self.check("--plan")["checks"]), 3)

    def test_turn_does_not_route_by_prior_edits_or_python_cache(self):
        self.package("test")
        bot = self.root / "bots/iiko-bufet"
        (bot / "tests").mkdir(parents=True)
        (bot / "tests/test_e2e.py").touch()
        self.script(bot / ".venv/bin/python", 'echo ok > ../../.git/bot')
        self.commit()
        (self.root / "HANDOFF.md").write_text("prior note")
        cache = bot / "__pycache__"
        cache.mkdir()
        (cache / "file.pyc").touch()
        self.assertEqual(len(self.check("--plan")["checks"]), 1)
        self.prompt()
        (bot / "main.py").touch()
        result = self.stop()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(len(result["checks"]), 1)
        self.assertTrue((self.root / ".git/bot").is_file())
        self.assertEqual(len(self.check("--plan")["checks"]), 2)

    def test_stop_with_unrelated_pending_ui_uses_only_new_code(self):
        self.package("test", "smoke:ui")
        self.commit()
        (self.src / "old.tsx").write_text("// @ts-ignore")
        self.prompt()
        (self.src / "lib.ts").write_text("export const answer = 42")
        self.assertEqual(self.stop()["status"], "passed")
        self.assertEqual(self.check(code=1)["status"], "failed")

    def test_ui_plan_never_silently_accepts_unchecked_browser(self):
        self.package("quality:quick", "smoke:ui", "smoke:telegram")
        self.commit()
        (self.src / "Checkout.tsx").touch()
        plan = self.check("--plan")
        self.assertEqual(plan["review"]["risk"], "high")
        self.assertIn("independent", plan["review"]["required"])
        self.assertIn("visual", plan["review"]["required"])
        self.assertEqual(plan["checks"][-1]["command"], "npm run smoke:ui")
        self.assertEqual(self.check(code=2)["status"], "skipped")
        self.assertEqual((self.root / "ran").read_text().splitlines(), ["run quality:quick"])
        self.assertEqual(self.check("--ui-url", "http://127.0.0.1:3100")["status"], "passed")
        self.assertNotIn("telegram", (self.root / "ran").read_text())
        self.assertEqual(self.check("--ui-url", "https://example.org",code=2)["status"], "skipped")
        self.assertFalse(self.check("--plan", "--changed", "notes.md")["review"]["ui"])

    def test_new_client_server_dependency_is_blocked(self):
        self.package("test")
        page = self.src / "page.tsx"
        page.write_text("\"use client\"\nimport fs from 'node:fs'\n")
        self.assertIn("node:fs", self.check(code=1)["reason"])
        self.commit()
        page.write_text(page.read_text() + "import type { Foo } from 'node:fs'\n")
        self.assertEqual(self.check()["status"], "passed")
        page.write_text(page.read_text() + "const x = require('server-only')\n")
        self.assertIn("server-only", self.check(code=1)["reason"])

    def test_risk_from_code_and_review_brief(self):
        self.package("test", "check:architecture")
        base = self.commit()
        (self.src / "math.ts").write_text("export const calculateDiscount = amount => amount * .2\n")
        self.commit()
        brief = self.check("--base", base, "--brief")
        self.assertIn("independent", brief["review"]["required"])
        self.assertIn("src/math.ts", brief["brief"])
        self.assertIn(base, brief["brief"])
        self.assertFalse((self.root / "ran").exists())
        self.assertIn("npm run check:architecture", self.check("--base", base)["reason"])

    def test_deleted_suite_is_not_replaced_by_menu_checks(self):
        self.package("check", "test")
        bot = self.root / "bots/iiko-bufet/tests"
        bot.mkdir(parents=True)
        case = bot / "test_e2e.py"
        case.touch()
        self.commit()
        case.unlink()
        self.assertIn("bot", self.check(code=2)["reason"])

    def test_slow_bot_suite_has_explicit_pending_state(self):
        bot = self.root / "bots/iiko-bufet"
        (bot / "tests").mkdir(parents=True)
        (bot / "tests/test_e2e.py").touch()
        (bot / "tests/test_procurement.py").touch()
        self.script(bot / ".venv/bin/python", 'echo "$*" >> ../../.git/bot')
        self.commit()
        (bot / "procurement.py").touch()
        fast = self.stop()
        self.assertEqual(fast["status"], "skipped")
        self.assertIn("full", fast["reason"])
        self.assertEqual(self.check()["status"], "passed")
        first, second = (self.root / ".git/bot").read_text().splitlines()
        self.assertIn("-p test_procurement", first)
        self.assertNotIn("-p", second)

    def test_codex_marks_review_separate_from_checks(self):
        self.package("test")
        self.commit()
        (self.src / "pricing.ts").touch()
        result = self.stop(hook_event_name="Stop", session_id="codex")
        self.assertIn("[passed]", result["systemMessage"])
        self.assertIn("independent", result["systemMessage"])

    def test_quality_does_not_count_chat_or_claim_acceptance(self):
        self.package("test")
        self.check("--plan")
        self.check("--brief")
        self.prompt()
        self.stop()
        self.assertFalse(Path(self.env["VIBECODE_QUALITY_STATE_FILE"]).exists())
        self.stop(conversationId="another")
        self.assertEqual(self.quality("report")["checks"]["passed"], 1)
        self.assertEqual(self.quality("report")["tasks"], 0)
        self.script(self.temp / "npm", "echo mock-private-error; exit 1")
        self.check(code=1)
        self.assertEqual(self.quality("report")["checks"]["failed"], 1)
        self.assertNotIn("mock-private-error", Path(self.env["VIBECODE_QUALITY_STATE_FILE"]).read_text())

    def test_bad_history_does_not_erase_evidence_or_hide_a_result(self):
        self.package("test")
        ledger = Path(self.env["VIBECODE_QUALITY_STATE_FILE"])
        ledger.write_text("invalid history")
        result = self.check()
        self.assertEqual(result["status"], "passed")
        self.assertIn("warning", result)
        self.assertEqual(ledger.read_text(), "invalid history")

    def test_change_needs_a_real_screen_and_owner_decision(self):
        from test_visual import png

        self.package("test")
        base = self.commit()
        (self.src / "Card.tsx").touch()
        folder = self.temp / "shots"
        folder.mkdir()
        current = folder / "card-390.png"
        current.write_bytes(png(b"\0\xff"))
        subprocess.run(
            [sys.executable, "-B", HOOKS.parent / "tools/visual.py", "approve", "card-390",
             current, "--owner-approved", "--keep", "scale", "--avoid", "badges"],
            cwd=self.root, env=self.env, capture_output=True, check=True, timeout=5,
        )
        self.assertIn("screenshots", self.check(code=2)["reason"])
        self.assertEqual(self.check("--screenshots", folder)["status"], "passed")
        record = ("record", "ui", "accepted", "--base", base, "--corrections", "0", "--evidence", "qa")
        self.quality(*record, code=2)
        self.quality(*record, "--owner-approved", code=2)
        self.submit(self.captured(base, task="ui", ui=True, independent=False))
        self.quality(*record, "--owner-approved", "--review", "peer")
        current.write_bytes(png(b"\xff\xff"))
        self.assertIn("changed_pixels", self.check("--screenshots", folder, code=1)["reason"])

    def test_quality_learns_only_from_distinct_tasks(self):
        self.package("test")
        base = self.commit()
        def add(name, status, corrections, *opts, code=0):
            return self.quality("record", name, status, "--base", base, "--evidence", "qa-1",
                                "--corrections", str(corrections), *opts, code=code)
        add("task1", "accepted", 0)
        self.assertEqual(self.quality("report")["first_pass"], 1)
        add("task1", "escaped", 1, "--issue", "discount")
        add("task1", "escaped", 1, "--issue", "discount")
        self.assertEqual(self.quality("report")["lessons"], [])
        add("task2", "returned", 1, "--issue", "discount")
        report = self.quality("report")
        self.assertEqual((report["tasks"], report["escaped"], report["corrections"]), (2, 1, 2))
        self.assertEqual(report["lessons"][0]["action"], "add regression test")
        self.quality("link", "discount", "tests/no.py", code=2)
        test = self.root / "tests/test_discount.py"
        test.parent.mkdir()
        test.write_text("def test_sum(): assert 1 + 1 == 2")
        self.quality("link", "discount", "tests/test_discount.py", "--evidence", "suite-1")
        self.assertEqual(self.quality("report")["lessons"][0]["action"], "linked")
        add("task3", "escaped", 0, "--issue", "discount")
        self.assertEqual(self.quality("report")["lessons"][0]["action"], "revisit test")
        self.assertIn("discount", self.check("--brief")["brief"])
        (self.src / "pricing.ts").touch()
        add("task4", "accepted", 0, code=2)
        self.submit(self.receipt(base, "review-4", task="task4"))
        add("task4", "accepted", 0, "--independent-review", "review-4")
        self.assertEqual(self.quality("report")["first_pass"], 1)

    def test_project_catalog(self):
        names = {path.name for path in CATALOG.iterdir()}
        canonical = {p.parent.name for p in (HOOKS.parent / "skills").glob("*/SKILL.md")}
        self.assertEqual(names, (canonical - {"skill-creator"}) | {"workflow-architect"})
        for name in names:
            skill = CATALOG / name / "SKILL.md"
            self.assertIn(f"\nname: {name}\n", skill.read_text())
            for link in re.findall(r"\]\(([^)#]+)\)", skill.read_text()):
                if "://" not in link:
                    self.assertTrue((skill.resolve().parent / link).exists(), link)

    def test_nested_detection_and_execution(self):
        self.package("test", "typecheck")
        plan = self.check("--plan")
        self.assertEqual(Path(plan["root"]), self.root.resolve())
        self.assertFalse((self.root / "ran").exists())
        self.assertEqual(self.stop()["status"], "passed")
        self.assertEqual(
            (self.root / "ran").read_text().splitlines(), ["run typecheck", "run test"]
        )

    def test_named_aggregates_and_plain_js(self):
        for keys, expected in [
            (["typecheck", "quality:quick", "test"], ["npm run quality:quick"]),
            (["verify", "typecheck", "test"], ["npm run verify"]),
            (["check", "test"], ["npm run check", "npm run test"]),
        ]:
            self.package(*keys)
            self.assertEqual([c["command"] for c in self.check("--plan")["checks"]], expected)

    def test_python_uses_project_environment(self):
        (self.root / "pyproject.toml").write_text("[tool.pytest.ini_options]\n[tool.ruff]\n")
        (self.root / "tests").mkdir()
        self.script(self.root / ".venv/bin/python", 'echo "$*" >> ran')
        self.assertEqual(self.check()["status"], "passed")
        self.assertEqual(
            (self.root / "ran").read_text().splitlines(),
            ["-m ruff check src tests", "-m pytest -q"],
        )

    def test_failed_repeat_is_not_passed(self):
        self.script(self.root / "scripts/verify.sh", "echo broken; exit 1")
        first = self.stop()
        repeated = self.stop(continuationActive=True)
        self.assertEqual((first["decision"], first["status"]), ("continue", "failed"))
        self.assertEqual((repeated["decision"], repeated["status"]), ("stop", "failed"))
        self.assertIn("broken", repeated["reason"])
        self.script(self.root / "scripts/verify.sh", "exit 0")
        self.assertEqual(self.stop(continuationActive=True)["status"], "passed")

    def test_missing_check_and_partial_failure(self):
        self.package("dev")
        self.assertEqual(self.stop()["status"], "skipped")
        self.assertEqual(self.check(code=2)["status"], "skipped")
        self.package("typecheck", "lint", "test")
        self.script(self.temp / "npm", 'test "$2" != lint')
        result = self.check(code=1)
        self.assertEqual(
            [item["status"] for item in result["checks"]], ["passed", "failed", "skipped"]
        )

    def test_scope_and_guard_across_commits(self):
        self.package("test")
        base = self.commit()
        (self.src / "saved.ts").write_text("test.skip('case', () => {})\n")
        self.commit()
        self.assertEqual(self.stop()["status"], "skipped")
        self.assertEqual(self.check("--base", base, code=1)["status"], "failed")
        (self.src / "staged file.ts").touch()
        self.git("add", "src/staged file.ts")
        (self.src / "saved.ts").write_text("updated")
        (self.src / "new.ts").write_text("// @ts-ignore\n")
        result = self.check("--scope", "--base", base)
        self.assertEqual(result["committed"], ["src/saved.ts"])
        self.assertEqual(result["staged"], ["src/staged file.ts"])
        self.assertEqual(result["unstaged"], ["src/saved.ts"])
        self.assertEqual(result["untracked"], ["src/new.ts"])
        self.assertIn("src/new.ts", self.stop()["reason"])
        self.assertEqual(
            self.check("--scope", "--base", "missing-ref", code=2)["status"], "skipped"
        )

    def test_initial_tree(self):
        self.assertEqual(self.check("--scope")["head"], "EMPTY")
        (self.src / "new.ts").write_text("// @ts-ignore\n")
        self.git("add", "-A")
        self.assertEqual(self.stop()["status"], "failed")
        self.commit()
        self.assertEqual(self.check("--scope", "--base", "EMPTY")["committed"], ["src/new.ts"])

    def test_timing_out_stops_the_suite(self):
        self.package("typecheck", "test")
        self.script(self.temp / "npm", "sleep 10")
        result = self.check("--timeout", "1", code=1)
        self.assertIn("timed out", result["reason"])
        self.assertEqual([item["status"] for item in result["checks"]], ["failed", "skipped"])

    def test_evaluation_catches_per_case_regressions_and_missing_evidence(self):
        evaluator = [sys.executable, "-B", ROOT / "scripts/evaluate-harness.py"]
        report = self.invoke(evaluator)
        for item in report.values():
            item.update(skills=[], passed=True, corrections=0, evidence="test fixture")
        report["new-screen"]["skills"] = ["frontend-design"]
        before = self.temp / "before.json"
        after = self.temp / "after.json"
        before.write_text(json.dumps(report))
        self.invoke([*evaluator, before, before])
        report["new-screen"].update(skills=[], passed=False, corrections=1)
        after.write_text(json.dumps(report))
        result = self.invoke([*evaluator, before, after], code=1)
        self.assertEqual(result["new-screen"]["regressions"], ["passed", "routed", "corrections"])
        report["new-screen"]["evidence"] = ""
        after.write_text(json.dumps(report))
        result = subprocess.run(
            [*evaluator, before, after], capture_output=True, check=False, text=True
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("new-screen", result.stderr)

    def test_codex_events_through_registered_commands(self):
        config = json.loads((ROOT / ".codex/hooks.json").read_text())["hooks"]
        (self.root / "plugins").symlink_to(ROOT / "plugins", target_is_directory=True)

        def event(name, **fields):
            entry = config[name][0]
            command = entry["hooks"][0]["command"]
            payload = {
                "hook_event_name": name,
                "session_id": "test",
                "cwd": str(self.src),
                **fields,
            }
            return self.invoke(["sh", "-c", command], payload)

        self.assertRegex("Bash", config["PreToolUse"][0]["matcher"])
        self.assertEqual(event("PreToolUse", tool_input={"command": "ls"}), {})
        reply = event("PreToolUse", tool_input={"command": "git push --force"})
        self.assertEqual(reply["hookSpecificOutput"]["permissionDecision"], "ask")
        transcript = self.temp / "transcript"
        transcript.write_text("x" * 305000)
        reply = event("UserPromptSubmit", transcript_path=str(transcript))
        self.assertIn("additionalContext", reply["hookSpecificOutput"])
        self.assertEqual(event("UserPromptSubmit", transcript_path=str(transcript)), {})
        self.assertIn("[skipped]", event("Stop")["systemMessage"])
        self.script(self.root / "scripts/verify.sh", "exit 1")
        self.assertEqual(event("Stop")["decision"], "block")
        self.assertIn("[failed]", event("Stop", stop_hook_active=True)["systemMessage"])
        self.script(self.root / "scripts/verify.sh", "exit 0")
        self.assertIn("[passed]", event("Stop")["systemMessage"])
