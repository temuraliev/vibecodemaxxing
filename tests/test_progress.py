"""Public hook contracts on a disposable working tree. Nothing here opens a client."""
import io
import json
import os
import re
import runpy
import shlex
import sys
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from test_harness import HOOKS, ROOT, ProjectFixture
from test_visual import png

sys.path.insert(0, str(HOOKS))
import progress


class ProgressFixture(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.home = self.temp / "home"
        self.env["HOME"] = str(self.home)
        self.shell = "Bash"
        self.script(self.root / "scripts/verify.sh", "exit 0")
        (self.src / "note").write_text("initial")
        self.base = self.commit()
        self.screen = self.src / "Demo.html"
        self.client(True)

    def client(self, codex):
        self.env.pop("CODEX_THREAD_ID", None)
        self.codex = codex
        self.shell = "Bash" if codex else "run_command"
        self.chat = "one"
        self.home = self.temp / ("codex" if codex else "antigravity")
        self.env["HOME"] = str(self.home)
        self.screen.unlink(missing_ok=True)

    def run_handler(self, command, payload=None, code=0):
        argv = shlex.split(command) if isinstance(command, str) else command
        path, = [Path(arg) for arg in argv if str(arg).endswith(".py") and Path(arg).parent == HOOKS]
        args = [str(path)] + list(argv[next(i for i, a in enumerate(argv) if str(a) == str(path)) + 1:])
        output = io.StringIO()
        with (chdir(self.src), patch.dict(os.environ, self.env, clear=True), redirect_stdout(output),
              patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), patch.object(sys, "argv", args)):
            try:
                runpy.run_path(str(path), run_name="__main__")
            except SystemExit as result:
                self.assertEqual(result.code, code, output.getvalue())
            else:
                self.assertEqual(code, 0)
        return json.loads(output.getvalue())

    def event_hook(self, kind, name="", **inputs):
        if self.codex:
            payload = dict(hook_event_name=kind, session_id=self.chat, cwd=str(self.root), **inputs)
            config = json.loads((ROOT / ".codex/hooks.json").read_text())["hooks"]
            if name:
                payload["tool_name"] = name
        else:
            payload = dict(hookEventName=kind, conversationId=self.chat,
                           workspacePaths=[str(self.root)], **inputs)
            group = {"PreToolUse": "safety-guard", "PreInvocation": "session-guard",
                     "Stop": "verify-on-stop"}[kind]
            config = json.loads((HOOKS.parent / "hooks.json").read_text())["vibecode-" + group]
        entry, = [e for e in config[kind] if re.fullmatch(e.get("matcher", ".*"), name)]
        command = entry.get("hooks", [entry])[0]["command"]
        command = command.replace("$(git rev-parse --show-toplevel)", str(ROOT)).replace(
            "./hooks/", str(HOOKS) + "/")
        if self._testMethodName == "test_registered_commands":
            return self.invoke(["sh", "-c", command], payload)
        return self.run_handler(command, payload)

    def ask(self, value, **extra):
        if self.codex:
            result = self.event_hook("UserPromptSubmit", prompt=value, **extra)
        else:
            result = self.event_hook("PreInvocation", lastUserInput=value, **extra)
        return json.dumps(result, ensure_ascii=False)

    def start(self, text="Сделай новый экран корзины"):
        message = self.ask(text)
        task = re.search(r"wf-[0-9a-f]{16}\b", message)
        self.assertIsNotNone(task, "missing-checkpoint " + message)
        self.task = task.group()
        return message

    def write(self, name="src/Demo.html", extra=""):
        if self.codex:
            body = "*** Begin Patch\n*** Add File: " + name + "\n+test\n" + extra + "*** End Patch"
            return self.denied("apply_patch", command=body)
        return self.denied("write_file", Path=str(self.root / name))

    def denied(self, name, **args):
        if self.codex:
            result = self.event_hook("PreToolUse", name, tool_input=args)
            return result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
        result = self.event_hook("PreToolUse", name, toolCall=dict(name=name, args=args))
        return result["decision"] == "deny"

    def bash(self, cmd):
        return self.denied(self.shell, **({"command": cmd} if self.codex else {"CommandLine": cmd}))

    def mark(self, *args, code=0):
        caller = (dict(hook_event_name="UserPromptSubmit", session_id=self.chat) if self.codex
                  else dict(hookEventName="PreInvocation", conversationId=self.chat))
        return self.run_handler([HOOKS / "progress.py", self.task, *args, "--session",
                                 progress.session(caller, self.root)], code=code)

    def approve_spec(self, receipt):
        draft = self.temp / "draft.md"
        draft.write_text("A confirmed delivery posts once.")
        self.mark("spec-read", "peer", "read-" + receipt, str(draft))
        return self.mark("spec-review", "peer", receipt, str(draft))

    def options(self):
        self.mark("options", "wide", "editorial", "grid", "src/Demo.html")

    def end_turn(self):
        return self.event_hook("Stop", terminationReason="NO_TOOL_CALL")

    def view(self, device, snapshot, code=0, wrong=False):
        width, height = (390, 844) if (device == "mobile") != wrong else (1280, 800)
        image = self.temp / (device + ".png")
        image.write_bytes(png(bytes(width), height=height))
        return self.mark("checked", device, snapshot, str(image), code=code)


class ProgressTests(ProgressFixture):
    def test_registered_commands(self):
        for codex in (True, False):
            self.client(codex)
            self.start()
            self.assertTrue(self.write(), "premature-edit")
            self.assertTrue(self.bash("touch src/test"))
            self.assertIn(self.task, str(self.end_turn()))

    def test_choice_before_any_code(self):
        for codex in (True, False):
            self.client(codex)
            self.start("Сделай новый экран sample-opaque")
            self.assertTrue(self.write(), "premature-edit")
            self.assertTrue(self.bash("echo bad >src/Demo.html"))
            self.assertFalse(self.bash("git status --short"))
            self.assertFalse(self.bash(f"python3 -B {HOOKS}/progress.py {self.task} status"))
            self.ask("берём второй")
            self.options()
            for reply in ("давай", "интересно", "он сказал «берём второй»", "не выбираю второй"):
                self.ask(reply)
                self.assertTrue(self.write(), reply)
            self.ask("Берём второй!")
            self.assertFalse(self.write())
            self.assertTrue(self.write("src/Other.html"))
            self.assertTrue(self.bash("touch src/Other.html"))
            self.assertFalse(self.bash("cat src/note"))
            if codex:
                self.assertTrue(self.write(extra="*** Add File: src/Other.html\n+bad\n"))
                self.assertTrue(self.write(extra="*** Move to: src/Other.html\n"))
            else:
                self.assertTrue(self.denied("edit_file", Path="src/Other.html"))
            self.assertEqual(self.mark("status")["choice"], 2)
            self.assertNotIn("sample-opaque", "".join(p.read_text() for p in self.home.rglob("*.json")))

    def test_views_must_match_one_version_and_approval(self):
        for codex in (True, False):
            self.client(codex)
            self.start("Сделай новый экран оплаты")
            self.mark("spec-read", "peer", "draft-1", str(self.src / "note"), code=2)
            self.options()
            self.ask("выбираю вариант 2")
            self.assertTrue(self.write(), "missing-draft")
            self.approve_spec("draft-2")
            self.assertFalse(self.write())
            self.screen.write_text("A")
            first = self.mark("status")["snapshot"]
            self.view("mobile", first, wrong=True, code=2)
            self.view("mobile", first)
            self.screen.write_text("B")
            self.end_turn()
            second = self.mark("status")["snapshot"]
            self.assertNotEqual(first, second)
            self.view("desktop", first, code=2)
            self.assertEqual(self.view("desktop", second)["views"], ["desktop"], "mixed-versions")
            self.ask("утверждаю эталон")
            self.assertTrue(self.write("src/Other.html"))
            self.assertEqual(self.view("mobile", second)["step"], "reference")
            self.ask("«утверждаю эталон»")
            self.assertTrue(self.write("src/Other.html"))
            if not codex:
                self.ask("утверждаю эталон", invocationNum=1)
                self.assertTrue(self.write("src/Other.html"))
            self.ask("Утверждаю эталон.")
            self.assertFalse(self.write("src/Other.html"))
            self.assertTrue(self.bash("rm -rf /"), "ordinary-safety-still-active")

    def test_stop_saves_prototype_version_and_moves_only_on_request(self):
        for codex in (True, False):
            self.client(codex)
            self.start()
            self.options()
            self.ask("берём второй")
            self.screen.write_text("A")
            result = self.end_turn()
            self.assertIn(self.task, str(result), "missing-stop-checkpoint")
            self.assertEqual(self.mark("status")["checks"], "pending")
            self.assertIn("skipped", str(result))
            self.chat = "two"
            self.assertNotIn(self.task, self.ask("продолжай"))
            message = self.ask("Продолжи задачу " + self.task)
            for value in ("Resumed current", "editorial", "prototype", self.base, "pending"):
                self.assertIn(value, message)
            self.assertFalse(self.mark("status")["authorizes_actions"])
            self.assertFalse(self.write())
            self.assertTrue(self.write("other.tsx"))
            self.chat = "one"
            self.assertTrue(self.write(), "previous-session")
            self.chat = "two"
            self.ask("отмени задачу " + self.task)
            self.assertFalse(self.write("other.tsx"))

    def test_stale_transfer_and_stop_never_refresh_a_checkpoint(self):
        for codex in (True, False):
            self.client(codex)
            self.start("Измени расчёт скидки")
            self.assertTrue(self.write(), "risk")
            self.approve_spec("draft")
            self.assertFalse(self.write())
            old = self.mark("status")
            request = "Продолжи задачу " + self.task
            self.chat = "other"
            note = self.src / "note"
            note.write_text("staged")
            self.git("add", "src/note")
            note.write_text("initial")
            self.assertIn("stale", self.ask(request))
            self.assertTrue(self.write(), "stale-index")
            self.end_turn()
            self.git("restore", "--staged", "src/note")
            branch = self.git("branch", "--show-current")
            self.git("switch", "-q", "-c", "side" + str(codex))
            self.assertIn("stale", self.ask(request))
            self.git("switch", "-q", branch)
            self.assertIn("Resumed current", self.ask(request))
            self.assertEqual(self.mark("status"), old)

    def test_plan_and_small_edit_remain_light(self):
        for codex in (True, False):
            self.client(codex)
            for text in ("Обсудим экран оплаты", "Составь план нового экрана", "Исправь заголовок корзины"):
                self.assertNotRegex(self.ask(text), r"wf-[0-9a-f]{16}")
            self.assertFalse(self.write())
            self.assertFalse(list(self.home.rglob("*.json")))

    def test_unobserved_write_detected_at_stop(self):
        for codex in (True, False):
            self.client(codex)
            self.start()
            old = self.mark("status")
            self.screen.write_text("changed outside hook")
            self.assertIn("stale", str(self.end_turn()))
            self.assertTrue(self.write())
            self.screen.unlink()
            self.assertEqual(old, self.mark("status"))

    def test_same_chat_cannot_refresh_an_outdated_resume(self):
        for codex in (True, False):
            self.client(codex)
            self.start("Измени расчёт скидки")
            self.approve_spec("draft-1")
            old = self.mark("status")
            self.screen.write_text("external")
            request = "Продолжи задачу " + self.task
            self.assertIn("stale", self.ask(request))
            self.assertTrue(self.write(), "stale-same-session")
            self.end_turn()
            self.screen.unlink()
            self.assertIn("Resumed current", self.ask(request))
            self.assertEqual(self.mark("status"), old)

    def test_prototype_must_not_escape_links_or_bypass_other_gates(self):
        self.start("Измени расчёт скидки")
        self.ask("Сделай новый экран")
        self.mark("spec-read", "peer", "draft", str(self.src / "note"), code=2)
        self.options()
        self.ask("Выбираю первый вариант")
        self.assertTrue(self.write())
        self.approve_spec("draft")
        self.screen.symlink_to(self.src / "note")
        self.assertTrue(self.write())
        self.screen.unlink()
        self.assertTrue(self.bash("git diff --output=src/Demo.html"))
        self.assertTrue(self.bash("cat src/note && touch src/Demo.html"))
        self.assertFalse(self.write())

    def test_repeat_view_after_an_edit_is_required_before_acceptance(self):
        self.start()
        self.options()
        self.ask("выбираю 3")
        self.screen.write_text("A")
        stamp = self.mark("status")["snapshot"]
        self.view("mobile", stamp)
        self.view("desktop", stamp)
        self.screen.write_text("B")
        self.ask("Утверждаю эталон.")
        self.assertTrue(self.write("src/Other.html"))
        self.assertEqual(self.mark("status")["views"], [])
        self.chat = "different"
        self.ask("Продолжи задачу " + self.task)
        self.chat = "one"
        self.assertTrue(self.bash(f"python3 -B {HOOKS}/progress.py {self.task} checked mobile {stamp} /tmp/a.png"))

    def test_unrelated_task_and_corrupt_state(self):
        self.start()
        path, = self.home.rglob("*.json")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.chat = "second"
        self.assertFalse(self.write())
        self.chat = "one"
        path.write_text("{broken")
        self.assertTrue(self.write())
        self.assertIn("stale", str(self.end_turn()))
        self.assertEqual(path.read_text(), "{broken")

    def test_check_that_changes_files_does_not_certify_another_version(self):
        self.script(self.root / "scripts/verify.sh", "printf B > src/Demo.html")
        self.base = self.commit()
        self.start()
        self.options()
        self.ask("выбираю первый")
        self.screen.write_text("A")
        state = self.mark("status")
        self.view("mobile", state["snapshot"])
        self.assertIn("skipped", str(self.end_turn()))
        self.assertEqual(self.screen.read_text(), "A")
        self.view("desktop", state["snapshot"])
        self.ask("утверждаю эталон")
        (self.src / "Other.html").write_text("second")
        self.assertIn("stale", str(self.end_turn()))
        self.assertEqual(self.screen.read_text(), "B")
        self.assertEqual(self.mark("status")["checks"], "pending")
        self.chat = "different"
        self.assertIn("stale", self.ask("Продолжи задачу " + self.task))
        self.assertTrue(self.write())

    def test_explicit_activation_for_path_risk_preserves_original_base(self):
        for codex in (True, False):
            self.client(codex)
            message = self.ask("Добавь фильтр по марке")
            actor = re.search(r"Workflow session ([0-9a-f]{64})", message)[1]
            args = [HOOKS / "progress.py", "start", "feature", "--session", actor, "--high-risk"]
            self.task = self.run_handler(args)["task"]
            self.assertTrue(self.write())
            self.run_handler(args, code=2)
            self.approve_spec("review-27")
            self.assertFalse(self.write())
            self.screen.write_text("working")
            self.commit()
            self.assertIn(self.task, str(self.end_turn()))
            self.chat = "continued"
            self.assertIn("Resumed current", self.ask("Продолжи задачу " + self.task))
            self.assertEqual(self.mark("status")["base"], self.base)
            self.screen.unlink()
            self.base = self.commit()

    def test_raise_risk_on_existing_screen_before_writes(self):
        for codex in (True, False):
            self.client(codex)
            self.start()
            self.mark("options", "a", "b", "c", "src/auth/checkout.tsx")
            self.ask("берём второй")
            self.assertTrue(self.write("src/auth/checkout.tsx"), "sensitive-prototype")
            self.approve_spec("auth-design-1")
            self.assertFalse(self.write("src/auth/checkout.tsx"))
            self.ask("отмени задачу " + self.task)
            self.start()
            self.options()
            self.ask("выбираю первый")
            self.assertEqual(self.mark("raise-risk")["step"], "spec-read")
            self.assertTrue(self.write(), "escalate-current-task")
            self.approve_spec("billing-design-2")
            self.assertFalse(self.write())

    def test_unbound_session_cannot_record_a_review(self):
        for codex in (True, False):
            self.client(codex)
            self.start("Измени расчёт скидки")
            cmd = f"python3 -B {HOOKS}/progress.py {self.task} spec-read peer x {self.src / 'note'}"
            self.chat = "different"
            self.assertTrue(self.bash(cmd), "unbound-review")
            self.mark("spec-read", "peer", "x", str(self.src / "note"), code=2)
            self.chat = "one"
            self.assertTrue(self.write())
            self.approve_spec("confirmed")
            self.assertFalse(self.write())

    def test_missing_git_snapshot_blocks_the_tracked_session(self):
        self.git("init", "-q", "embedded")
        for codex in (True, False):
            self.client(codex)
            self.assertIn("unavailable", self.ask("Сделай новый экран"))
            self.assertTrue(self.write(), "missing-baseline")
            self.assertTrue(self.bash("touch src/test"))
            self.assertFalse(self.bash("git status --short"))
            self.assertIn("stale", str(self.end_turn()))
            self.assertTrue(self.write())

    def test_payment_title_and_calculation_take_different_paths(self):
        for codex in (True, False):
            self.client(codex)
            reply = self.ask("Исправь опечатку в заголовке экрана оплаты")
            self.assertIn("--intent ui-edit", reply)
            self.assertNotIn("--high-risk", reply)
            self.assertFalse(self.write())
            self.start("Исправь расчёт оплаты")
            self.assertTrue(self.write())
