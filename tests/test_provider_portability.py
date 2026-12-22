"""Exercise the actual local plugin commands. No provider, account or model required."""
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

import test_agency_flow as flow
from test_progress import HOOKS, ROOT, ProgressFixture


PLUGIN = HOOKS.parent
TOOLS = PLUGIN / "tools"
PREFIX = "vibecode-harness:"


class Portable(ProgressFixture):
    agency = flow.AgencyFlow.agency
    case = flow.AgencyFlow.case
    change = flow.AgencyFlow.change
    open_case = flow.AgencyFlow.open_case
    approve = flow.AgencyFlow.approve

    def test_manifest_only_change_protects_executable_hook_configuration(self):
        manifest = "plugins/vibecode-harness/.claude-plugin/plugin.json"
        report = self.check("--plan", "--changed", manifest)
        self.assertIn("independent", report["review"]["required"])
        self.assertIn("decision", report["review"]["required"])
        normal = self.check("--plan", "--changed", "fixtures/plugin.json")
        self.assertEqual(normal["review"]["risk"], "normal")

    def setUp(self):
        super().setUp()
        # The harness enables turn control for itself through the tracked project settings.
        self.env.update(json.loads((ROOT / ".claude/settings.json").read_text())["env"])

    def registered(self, kind, match=""):
        manifest = json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text())
        group, = [g for g in manifest["hooks"][kind] if re.search(g.get("matcher", ".*"), match)]
        hook, = group["hooks"]
        self.env.setdefault("CLAUDE_PLUGIN_ROOT", str(PLUGIN))
        return ["sh", "-c", hook["command"]]

    def claude(self, kind, **overrides):
        data = dict(hook_event_name=kind, cwd=str(self.root), session_id=self.chat)
        data.update(overrides)
        return self.invoke(self.registered(kind, data.get("tool_name", data.get("agent_type", ""))), data)

    def ask_claude(self, text):
        result = self.claude("UserPromptSubmit", prompt=text)["hookSpecificOutput"]
        self.assertEqual(result["hookEventName"], "UserPromptSubmit")
        return result["additionalContext"]

    def permission(self, name, **args):
        reply = self.claude("PreToolUse", tool_name=name, tool_input=args)
        return reply.get("hookSpecificOutput", {}).get("permissionDecision")

    def test_other_projects_get_rules_and_profiles_without_turn_control(self):
        rules = (PLUGIN / "rules/AGENTS.md").read_text().strip()
        enabled = self.claude("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Workflow session", enabled)
        for value in (None, "", "0", "true"):
            self.env.pop("VIBECODE_CLAUDE_HOOKS", None)
            if value is not None:
                self.env["VIBECODE_CLAUDE_HOOKS"] = value
            for source in ("startup", "clear", "compact", "later-version"):
                message = self.claude("SessionStart", source=source)["hookSpecificOutput"]["additionalContext"]
                self.assertIn(rules, message)
                self.assertNotIn("Workflow session", message)
                self.assertIn("Контроль хода в этом проекте не включён", message)
            for source in ("resume", "fork"):
                self.assertEqual(self.claude("SessionStart", source=source), {})
            self.assertIn("qa_engineer", str(self.claude("SubagentStart", agent_type=PREFIX + "qa_engineer")))
            # A renamed checkout must not stop another project's chat. Broken input stays silent as well.
            for plugin in (str(PLUGIN), str(self.temp / "moved")):
                self.env["CLAUDE_PLUGIN_ROOT"] = plugin
                for kind, name in (("UserPromptSubmit", ""), ("PreToolUse", "Bash"), ("Stop", "")):
                    result = subprocess.run(self.registered(kind, name), cwd=self.src, env=self.env, input="{broken",
                                            text=True, capture_output=True, timeout=10)
                    self.assertEqual((result.returncode, result.stdout), (0, ""), (kind, value, result.stderr))
            self.env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN)
        self.assertFalse(list(self.home.glob("**/progress/*.json")))

    def test_manifest_shared_rules_and_scoped_skill_names_for_all_roles(self):
        message = self.claude("SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertIn((PLUGIN / "rules/AGENTS.md").read_text().strip(), message)
        self.assertIn(str(PLUGIN), message)
        self.assertIn("agents/workflow_architect.md", message)
        self.assertEqual(self.claude("SubagentStart", agent_type="other:software_engineer"), {})
        command = [sys.executable, "-IB", TOOLS / "specialist_brief.py"]
        routes = self.invoke([*command, "--list"])
        steps = [dict(id=role, role=role, task="Read", accept="Report") for role in routes]
        ready = self.invoke([*command, "--client", "claude"],
                            dict(project="Demo", topic="Pilot", goal="Test", steps=steps))["ready"]
        self.assertEqual(len(routes), len(ready))
        agents = {job["agent"] for job in ready}
        self.assertEqual(len(agents), 5)
        for job in ready:
            role = routes[job["id"]]
            self.assertEqual(job["agent"], PREFIX + role["agent"])
            self.assertIn("/" + PREFIX + role["skill"], job["message"])
            self.assertIn("agents/" + role["agent"].replace("-", "_") + ".md", job["message"])
        skills = set()
        for agent in agents:
            context = self.claude("SubagentStart", agent_type=agent)["hookSpecificOutput"]["additionalContext"]
            selected = set(re.findall(r"/vibecode-harness:([a-z-]+)", context))
            profile = PLUGIN / "agents" / (agent.split(":")[1].replace("-", "_") + ".md")
            expected = json.loads(re.search(r"^skills: (.+)$", profile.read_text(), re.M)[1])
            self.assertEqual(selected, {p.split("/")[-1] for p in expected})
            skills.update(selected)
        self.assertEqual(skills, {p.parent.name for p in (PLUGIN / "skills").glob("*/SKILL.md")})

    def test_queue_repeated_reservation_and_shared_limit(self):
        self.open_case()
        steps = [dict(id=k, role=k, task="Check", accept="Report") for k in ("qa", "product", "maps")]
        self.approve(dict(flow.sample_plan(), steps=steps))
        job = dict(id="qa", client="claude")
        first = self.change("reserve", job)["delivery"]
        self.assertIn("/vibecode-harness:diff-review", first["message"])
        self.assertEqual(first, self.change("reserve", job)["delivery"])
        self.change("reserve", dict(job, client="codex"), error=True)
        self.change("reserve", dict(id="maps", client="antigravity"))
        self.change("reserve", dict(id="product", client="codex"), error=True)
        self.assertEqual(self.case()["queue"]["resources"]["active"], 2)

    def test_codex_claude_antigravity_same_external_id_one_checkpoint(self):
        self.start("Измени платёжную логику в хуке")
        self.end_turn()
        request = "Продолжи задачу " + self.task
        hint = self.ask_claude(request)
        self.assertIn("Resumed current", hint)
        self.assertIn("spec-read", hint)
        actor = re.search("Workflow session ([0-9a-f]{64})", hint)[1]
        path = str(self.src / "note")
        self.assertEqual(self.permission("Bash", command="touch file"), "deny")
        self.assertEqual(self.permission("Write", file_path=path), "deny")
        self.assertIsNone(self.permission("Bash", command="git status"))
        self.mark("status", code=2)
        cli = [sys.executable, "-B", HOOKS / "progress.py", self.task]
        draft = self.temp / "draft"
        draft.write_text("Test once")
        for stage, report in (("spec-read", "read"), ("spec-review", "checked")):
            self.invoke([*cli, stage, "qa", report, draft, "--session", actor])
        self.assertIsNone(self.permission("Edit", file_path=path))
        self.assertTrue(self.write())
        self.assertTrue(self.bash("touch file"))
        (self.src / "note").write_text("edited")
        self.codex = False
        self.shell = "run_command"
        self.assertIn("stale", self.ask(request))
        self.assertTrue(self.write())
        result = self.claude("Stop", stop_hook_active=False)
        self.assertIn("passed", str(result))
        self.git("add", "src/note")
        self.assertIn("stale", self.ask(request))
        self.git("restore", "--staged", "src/note")
        self.assertIn("Resumed current", self.ask(request))
        self.assertFalse(self.write())
        self.assertEqual(len(json.loads(Path(self.env["VIBECODE_TURN_STATE_FILE"]).read_text())), 3,
                         "separate-client-turns")
        self.assertEqual(self.permission("Edit", file_path=path), "deny")
        self.invoke([*cli, "status", "--session", actor], code=2)
        status = self.mark("status")
        self.assertEqual(status["base"], self.base)
        self.assertEqual(status["independent"], "pending")
        self.assertFalse(status["accepted"])
        self.assertFalse(status["full_check"])
        self.mark("finish", code=2)
        self.assertIn("Resumed current", self.ask(request))
        self.codex = True
        self.assertIn("Resumed current", self.ask(request))
        self.assertFalse(self.write())
        self.assertEqual(self.mark("status")["snapshot"], status["snapshot"])

    def test_explicit_handoff_to_claude_runs_full_check_without_resetting_resources(self):
        self.start("Измени платёжную логику в хуке")
        self.approve_spec("approved")
        resource = [sys.executable, "-IB", TOOLS / "resources.py"]
        self.invoke([*resource, "reserve", self.task, "first", "qa", "standard"])
        self.invoke([*resource, "result", self.task, "first", "completed", "review"])
        (self.src / "note").write_text("v2")
        self.end_turn()
        view = self.mark("status")
        target = self.check("--scope", "--base", self.base)["review_target"]
        record = dict(target=target, intent=view["intent"], goal="One order", initial=[],
                      decisions=["Paid once"], done=["Updated"], next="Test failed retry",
                      checks=dict(passed=["turn"], failed=[], pending=["independent"]))
        helper = [sys.executable, "-B", TOOLS / "handoff.py"]
        self.invoke([*helper, "save", self.task], record)
        hint = self.ask_claude("Продолжи задачу " + self.task + " через session-handoff")
        actor = re.search("Workflow session ([0-9a-f]{64})", hint)[1]
        self.assertNotIn("Paid once", hint)
        self.assertEqual(self.permission("Write", file_path=str(self.src / "note")), "deny")
        received = self.invoke([*helper, "resume", self.task])
        self.assertEqual(received["note"], record)
        cli = [sys.executable, "-B", HOOKS / "progress.py", self.task]
        args = ["--session", actor]
        confirmed = self.invoke([*cli, "accept-handoff", received["revision"], *args])
        self.assertEqual(view, confirmed)
        self.assertEqual(self.invoke([*resource, "status", self.task])["used"], 1)
        self.assertTrue(self.write())
        self.assertTrue(self.invoke([*cli, "check", *args])["full_check"])
        self.invoke([*cli, "finish", *args], code=2)
        self.submit(self.receipt(self.base, task=self.task))
        done = self.invoke([*cli, "finish", *args])
        self.assertEqual(done["step"], "done")
        self.assertFalse(done["accepted"])

    def test_claude_ui_editor_scope_and_neutral_permissions(self):
        self.assertIsNone(self.permission("Bash", command="git status"))
        self.assertEqual(self.permission("Bash", command="git reset --hard"), "ask")
        self.assertEqual(self.permission("Bash", command="rm -rf /"), "deny")
        self.start()
        self.options()
        self.ask("берём второй")
        self.end_turn()
        self.ask_claude("Продолжи задачу " + self.task)
        for name in ("Write", "Edit", "MultiEdit"):
            self.assertIsNone(self.permission(name, file_path=str(self.screen)))
            self.assertEqual(self.permission(name, file_path=str(self.src / "other")), "deny")
        self.assertEqual(self.permission("NotebookEdit", notebook_path=str(self.screen)), "deny")
        self.assertEqual(self.permission("Bash", command="touch file"), "deny")
        for missing in (dict(session_id=""), dict(tool_input=None), dict(cwd=""),
                        dict(hook_event_name="UserPromptSubmit")):
            data = dict(tool_name="Write", tool_input=dict(file_path=str(self.screen)))
            reply = self.claude("PreToolUse", **(data | missing))
            self.assertEqual(reply["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_claude_stop_failure_retry_and_no_implicit_work(self):
        self.ask_claude("Обсудим идею")
        self.assertFalse(list(self.home.glob("**/progress/*.json")))
        self.script(self.root / "scripts/verify.sh", "exit 1")
        self.assertEqual(self.claude("Stop", stop_hook_active=False)["decision"], "block")
        second = self.claude("Stop", stop_hook_active=True)
        self.assertNotIn("decision", second)
        self.assertIn("failed", second["systemMessage"])

    def test_only_the_incumbent_can_save_a_scoped_note_while_waiting(self):
        self.start("Измени платёжную логику в хуке")
        helper = f"python3 -B {TOOLS}/handoff.py save "
        self.assertFalse(self.bash(helper + self.task), "save-at-spec-read")
        self.assertTrue(self.bash(helper + "other"))
        self.ask("Отмени задачу " + self.task)
        self.start()
        self.options()
        self.ask("берём второй")
        self.end_turn()
        request = "Продолжи задачу " + self.task
        self.ask_claude(request)
        command = helper + self.task
        target = self.check("--scope", "--base", self.base)["review_target"]
        note = dict(target=target, intent="new-ui", goal="Screen", initial=[], decisions=["Option 2"],
                    done=[], next="Check both", checks=dict(passed=[], failed=[], pending=["views"]))
        body = " <<'VIBECODE_NOTE'\n" + json.dumps(note) + "\nVIBECODE_NOTE"
        self.assertIsNone(self.permission("Bash", command=command), "save-at-prototype")
        self.assertIsNone(self.permission("Bash", command=command + body))
        rev = self.invoke(["sh", "-c", command + body])["revision"]
        update = command + " --previous " + rev
        self.assertIsNone(self.permission("Bash", command=update + body))
        self.assertNotEqual(self.invoke(["sh", "-c", update + body])["revision"], rev)
        for bad in (command + " && touch other", helper + "other", command + " --cwd elsewhere",
                    update + body + "\ntouch other", command + body.replace("'VIBECODE_NOTE'", "VIBECODE_NOTE"),
                    command + body + "\n" + body, "echo note | " + command):
            self.assertEqual(self.permission("Bash", command=bad), "deny", bad)
        self.assertIn("Pending session-handoff", self.ask(request + " через session-handoff"))
        self.assertTrue(self.bash(update))
        self.assertTrue(self.bash(command + body))

    def test_handoff_with_spaces_in_plugin_directory(self):
        plugin = self.temp / "local plugin"
        shutil.copytree(HOOKS, plugin / "hooks", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(TOOLS, plugin / "tools", ignore=shutil.ignore_patterns("__pycache__"))
        scripts = PLUGIN / "skills/business-analyst/scripts"
        shutil.copytree(scripts, plugin / scripts.relative_to(PLUGIN), ignore=shutil.ignore_patterns("__pycache__"))
        self.open_case()
        self.approve()
        recovery = self.agency("recover")["reply"]
        self.start("Измени платёжную логику в хуке")
        self.end_turn()
        note = dict(target=self.check("--scope", "--base", self.base)["review_target"],
                    intent=self.mark("status")["intent"], goal="One order", initial=[], decisions=[],
                    done=[], next="Review", checks=dict(passed=[], failed=[], pending=["qa"]))
        helper = "python3 -B " + shlex.quote(str(plugin / "tools/handoff.py"))
        save = helper + " save " + self.task
        self.assertEqual(self.invoke(["python3", "-B", plugin / "hooks/safety-guard.py"],
                                     dict(hook_event_name="PreToolUse", cwd=str(self.root), session_id=self.chat,
                                          tool_name="Bash", tool_input=dict(command=save))), {})
        self.invoke(["sh", "-c", save], note)
        hint = self.ask_claude("Продолжи задачу " + self.task + " через session-handoff")
        actor = re.search("Workflow session ([0-9a-f]{64})", hint)[1]

        def guarded(command):
            return self.invoke(["python3", "-IB", plugin / "hooks/claude.py", "PreToolUse"],
                               dict(hook_event_name="PreToolUse", cwd=str(self.root), session_id=self.chat,
                                    tool_name="Bash", tool_input=dict(command=command)))

        read = helper + " resume " + self.task
        self.assertEqual(guarded(read), {}, "quoted-read")
        self.assertEqual(guarded(read.replace("'", '"')), {})
        self.assertIn("deny", str(guarded(read.replace("'", ""))))
        receipt = self.invoke(["sh", "-c", read])
        self.assertEqual(receipt["status"], "current")
        cli = shlex.quote(str(plugin / "hooks/progress.py"))
        confirm = f"python3 -B {cli} {self.task} accept-handoff {receipt['revision']} --session {actor}"
        self.assertEqual(guarded(confirm), {})
        self.assertIn("deny", str(guarded(confirm + " && touch file")))
        self.assertEqual(self.invoke(["sh", "-c", confirm])["step"], "spec-read")
        self.mark("status", code=2)
        self.assertIn(actor, self.ask_claude(recovery))
        ledger = "python3 -IB " + shlex.quote(str(plugin / "tools/resources.py"))
        reserve = f"{ledger} reserve {self.task} read-1 qa complex"
        agency = "python3 -IB " + shlex.quote(str(plugin / "tools/agency.py"))
        status = f"{agency} status --session {actor}"
        for cmd in (reserve, status):
            with self.subTest(script=cmd.split("/")[-1].split(".")[0]):
                self.assertEqual(guarded(cmd), {})
                self.assertEqual(guarded(cmd.replace("'", '"')), {})
                self.assertIn("deny", str(guarded(cmd + " && touch file")))
                self.assertIn("deny", str(guarded(cmd.replace("'", ""))))
        self.assertIn("deny", str(guarded(status.replace(actor, "0" * 64))))
        self.assertIn("deny", str(guarded(reserve.replace(self.task, "other"))))
        self.assertEqual(self.invoke(["sh", "-c", status])["stage"], "build")
        self.assertEqual(self.invoke(["sh", "-c", reserve])["decision"], "reserved")
