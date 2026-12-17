"""Exercise both prompt protocols and the existing verification entry point."""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

from test_harness import HOOKS, ROOT, ProjectFixture

sys.path.insert(0, str(HOOKS))
import workflow


class WorkflowTests(ProjectFixture):
    def setUp(self):
        super().setUp()
        self.env["HOME"] = str(self.temp / "home")
        self.script(self.root / "scripts/verify.sh", "touch .git/unexpected")
        self.base = self.commit()

    def route(self, text, *, codex=True, **extra):
        if codex:
            payload = self.prompt(hook_event_name="UserPromptSubmit", session_id="codex",
                                  prompt=text, **extra)
            return payload.get("hookSpecificOutput", {}).get("additionalContext", "")
        payload = self.prompt(userMessage=text, **extra)
        return " ".join(x["systemMessage"]["systemMessage"] for x in payload.get("injectSteps", []))

    def test_prompts_suggest_without_retaining_or_echoing_input(self):
        for codex in (True, False):
            message = self.route("Обсудим новую корзину sample-opaque", codex=codex)
            self.assertIn("--intent discuss", message)
            self.assertNotIn("sample-opaque", message)
            for text, intent in [
                ("Обсудим новую корзину", "discuss"),
                ("Сделай новую корзину", "new-ui"),
                ("Исправь заголовок корзины", "ui-edit"),
                ("Не делай новый экран, только обсудим", "discuss"),
                ("Не меняй код. Как исправить скидку?", "discuss"),
                ("При ошибочном промокоде пропадает сообщение и меняется сумма. Исправь.", "fix"),
                ("Исправь заголовок, он не помещается на экране", "fix"),
                ("Подбери процесс изменения расчёта скидки", "plan"),
                ("Создай план для нового экрана", "plan"),
                ("Проверь задачу после двух коммитов", "review"),
                ("Продолжи задачу cart-x через session-handoff", "handoff"),
                ("Create a new screen", "new-ui"),
                ("Обнови AGENTS.md", "bootstrap"),
                ("Добавь фильтр по марке", "feature"),
            ]:
                prompt = text + " sample-opaque"
                event = (dict(hook_event_name="UserPromptSubmit", prompt=prompt) if codex
                         else dict(hookEventName="PreInvocation", userMessage=prompt))
                message = workflow.suggest(event)
                self.assertIn("--intent " + intent, message, text)
                self.assertNotIn("sample-opaque", message)
            self.assertNotIn("--intent new-ui", self.route("давай", codex=codex))
        for path in self.temp.glob("*.json"):
            self.assertNotIn("sample-opaque", path.read_text())
        self.assertFalse((self.root / ".git/unexpected").exists())

    def test_incomplete_or_quoted_prompts_do_not_propose_edits(self):
        for prompt in ("давай", "Сделай новый экран?", "Он сказал «исправь скидку»",
                       "Не начинай пока", "Не исправь, а просто посмотри", None,
                       {"text": "Fix it"}, "Создай экран " + "x" * 4000):
            self.assertFalse(workflow.suggest(dict(hook_event_name="UserPromptSubmit", prompt=prompt)))
        self.assertEqual(workflow.suggest(dict(hook_event_name="Stop", prompt="Сделай новый экран")), "")
        symptom = workflow.suggest(dict(hook_event_name="UserPromptSubmit",
                                         prompt="Неправильно считается скидка"))
        for expected in ("--intent fix", "--high-risk", "reproduce", "No project edits"):
            self.assertIn(expected, symptom)

    def test_high_risk_specification_and_implementation_are_separate(self):
        for intent, first in (("fix", "fix"), ("new-ui", "prototype"), ("feature", "test"),
                              ("ui-edit", "edit"), ("bootstrap", "instructions")):
            route = workflow.plan(intent, high=True)
            steps = route["steps"]
            pos = steps.index(first)
            self.assertEqual(steps[pos - 2:pos], ["spec-read", "spec-review"])
            ordinary = workflow.plan(intent)["steps"]
            self.assertNotIn("spec-read", ordinary)
            self.assertNotIn("spec-review", ordinary)
            self.assertEqual(steps[-2:], ["review", "independent"])
            self.assertEqual(steps.count("independent"), 1)
            self.assertFalse(route["delegated"])

    def test_skill_order_reflects_first_use_including_draft_review(self):
        expected = {
            "fix": ["systematic-debug", "diff-review", "verify-ui"],
            "feature": ["spec-interview", "plan-tdd", "diff-review", "verify-ui"],
            "new-ui": ["spec-interview", "frontend-design", "diff-review", "plan-tdd", "verify-ui"],
            "ui-edit": ["diff-review", "verify-ui"],
            "bootstrap": ["workflow-architect", "diff-review", "bootstrap-agents-md", "verify-ui"],
        }
        for intent, first_uses in expected.items():
            self.assertEqual(workflow.plan(intent, ui=True, high=True)["skills"], first_uses)
        self.assertEqual(workflow.plan("plan")["skills"], ["workflow-architect"])
        self.assertEqual(workflow.plan("fix", ui=True)["skills"],
                         ["systematic-debug", "verify-ui", "diff-review"])

    def test_intent_excludes_quoted_examples_and_cancelled_requests(self):
        def replies(prompt):
            return (workflow.suggest(dict(hook_event_name="UserPromptSubmit", prompt=prompt)),
                    workflow.suggest(dict(hookEventName="PreInvocation", userMessage=prompt)))

        for prompt in ("Сделай", "Исправь.", "Please fix!", "Давай сделай.",
                       "Он сказал „Исправь цену. Исправь заголовок“",
                       "Вот цитата. «Пример. Исправь скидку»", "> Сделай новый экран",
                       'She said "Change it. Fix the heading"'):
            self.assertEqual(replies(prompt), ("", ""), prompt)
        for prompt in ("Сделай новый экран, но пока не начинай", "Fix the cart, but not yet"):
            for reply in replies(prompt):
                self.assertIn("No project edits", reply)
                self.assertNotIn("--intent new-ui", reply)

    def test_new_interface_is_the_requested_object(self):
        create = (
            "Создай страницу с кнопкой", "Сделай сайт с нуля", "Разработай новый сайт для школы",
            "Добавь страницу бронирования", "Сделай мини-приложение с нуля", "Создай мини-апп",
            "Давай сделай Telegram Mini App", "Сделай лендинг для клуба", "Сделай сайт-визитку",
            "Build a website", "Create a Telegram Mini App", "Add a booking page", "Create a landing page",
            "Implement a landing page", "Make a website", "Make a Telegram Mini App",
            "Сделай мне сайт для клуба", "Сделай нам лендинг", "Добавь на сайт новую страницу",
            "Сделай новый экран оплаты", "Спроектируй мобильную страницу с заголовком",
        )
        other = (
            "Добавь аналитику на сайт", "Создай API для нового сайта", "Добавь текст на лендинг",
            "Поменяй цвет кнопки", "Добавь новую кнопку на существующую страницу",
            "Измени на сайте заголовок", "Создай кнопку для нового экрана", "Обсудим экран оплаты",
            "Сделай сайт быстрее", "Сделай страницу адаптивной", "Создай план для нового лендинга",
            "Не создавай новый сайт", "Он сказал «Создай сайт»", "Создай сайт?",
            "Add a new button to an existing page", "Create a test for a new page", "Update the website",
            "Add analytics to the new website", "Implement analytics for a new page",
            "Добавь новый фильтр на сайт", "Создай отчёт для нового сайта",
            "Make the website faster", "Добавь в новый сайт аналитику",
        )
        for text in create + other:
            for event in (dict(hook_event_name="UserPromptSubmit", prompt=text),
                          dict(hookEventName="PreInvocation", lastUserInput=text)):
                kind, _, ui, _ = workflow.request(event)
                self.assertEqual(kind == "new-ui", text in create, text)
                if text in create:
                    self.assertTrue(ui, text)

    def test_design_scope_ignores_label_value_and_prioritizes_redesign(self):
        for prompt, expected in [
                ("Сделай полный редизайн корзины и поменяй цвет кнопки", "new-ui"),
                ("Redesign the cart and change its title", "new-ui"),
                ("Замени заголовок на «Новый экран»", "ui-edit"),
                ('Rename the title to "New screen"', "ui-edit"),
                ("При ошибочном промокоде пропадает сообщение. Исправь.", "fix")]:
            for event in (dict(hook_event_name="UserPromptSubmit", prompt=prompt),
                          dict(hookEventName="PreInvocation", userPrompt=prompt)):
                self.assertIn("--intent " + expected, workflow.suggest(event), prompt)

    def test_routing_survives_one_time_reminder_and_disable(self):
        for codex in (True, False):
            for first in (True, False):
                reply = self.route("Сделай новый экран", initialNumSteps=80, codex=codex)
                self.assertEqual("session-handoff" in reply, first)
                self.assertIn("frontend-design", reply)
                self.assertIn("choice", reply)
            self.assertIn("--high-risk", self.route("Исправь расчёт скидки", codex=codex))
        self.env["VIBECODE_SESSION_GUARD"] = "0"
        self.assertFalse(self.route("Fix the discount bug"))

    def test_same_path_different_goals(self):
        plans = {}
        for intent in ("discuss", "new-ui", "ui-edit", "fix"):
            result = self.check("--plan", "--changed", "src/Cart.tsx", "--intent", intent)
            plans[intent] = result["workflow"]
        self.assertEqual(plans["discuss"]["steps"], ["discuss"])
        self.assertFalse(plans["discuss"]["edits"])
        self.assertNotIn("frontend-design", plans["ui-edit"]["skills"])
        self.assertIn("verify-ui", plans["ui-edit"]["skills"])
        self.assertEqual(plans["fix"]["steps"][0], "reproduce")
        self.assertIn("ui-check", plans["fix"]["steps"])
        self.assertEqual(plans["new-ui"]["steps"][:6],
                         ["requirements", "options", "choice", "prototype", "prototype-ui", "reference"])
        self.assertFalse((self.root / ".git/unexpected").exists())

    def test_existing_risk_and_indirect_ui_can_only_raise_requirements(self):
        for path, flags in [("src/price.py", []), ("src/total.py", ["--high-risk"])]:
            plan = self.check("--plan", "--intent", "fix", "--changed", path, "--ui-impact", *flags)
            self.assertIn("verify-ui", plan["workflow"]["skills"])
            self.assertIn("independent", plan["workflow"]["steps"])
            self.assertEqual(plan["review"]["independent"], "pending")
            self.assertFalse(plan["workflow"]["delegated"])
        (self.src / "total.py").write_text("discount = 1")
        brief = self.check("--brief", "--base", self.base, "--intent", "fix")
        self.assertIn("independent", brief["workflow"]["steps"])
        self.assertIn("reproduce", brief["brief"])
        self.assertFalse((self.root / ".git/unexpected").exists())

    def test_only_disjoint_work_can_be_proposed_and_never_started(self):
        args = ["--plan", "--intent", "feature", "--changed", "src/a.py", "--changed", "src/b.py"]
        initial = self.check(*args)["workflow"]
        self.assertEqual(initial["team"]["parallel"], "single")
        for extra, expected in [
                (["--part", "src/a.py", "--part", "src/b.py"], "candidate"),
                (["--part", "src/a.py", "--part", "src/a.py", "src/b.py"], "single"),
                (["--part", "src/a.py", "--part", "src/c.py"], "single"),
                (["--part", "src/a.py", "--part", "../b.py"], "single"),
                (["--part", "src/a.py", "--part", "src/b.py", "--high-risk"], "single")]:
            route = self.check(*args, *extra)["workflow"]
            self.assertEqual(route["team"]["parallel"], expected, extra)
            self.assertEqual(route["team"]["owner"], "lead")
            requirements = route["team"]["requires"]
            if "assigned-task" not in requirements or "explicit-permission" in requirements:
                self.fail("delegation-scope")
            self.assertIn("lead-integration-and-checks", requirements)
            self.assertFalse(route["delegated"])
        (self.src / "b.py").symlink_to(self.src / "a.py")
        route = self.check(*args, "--part", "src/a.py", "--part", "src/b.py")["workflow"]
        self.assertEqual(route["team"]["parallel"], "single")
        self.assertFalse((self.root / ".git/unexpected").exists())

    def test_brief_checks_current_materials_but_grants_no_approval(self):
        (self.src / "Cart.tsx").write_text("cart")
        args = ["--brief", "--base", self.base, "--intent", "ui-edit", "--high-risk"]
        brief = self.check(*args)
        route = brief["workflow"]
        self.assertEqual(route["team"]["reviewer"], "independent")
        evidence = self.temp / "seen.json"
        events = []
        for name in ["reuse", "spec-read", "spec-review", "edit", "checks", "ui-check", "review", "independent"]:
            artifact = self.temp / (name + ".txt")
            artifact.write_text("observed " + name)
            events.append(dict(step=name, file=artifact.name,
                               sha256=hashlib.sha256(artifact.read_bytes()).hexdigest()))
        seen = dict(target=brief["review_target"], intent="ui-edit",
                    skills=["diff-review", "verify-ui"], observations=events)
        evidence.write_text(json.dumps(seen))
        observed = [*args, "--observations", evidence]
        result = self.check(*observed)
        self.assertTrue(result["observed"]["documented"])
        self.assertTrue(result["observed"]["routed"])
        self.assertEqual(result["review"]["independent"], "pending")
        self.assertEqual(result["review"]["ui_evidence"], "pending")
        seen["skills"].insert(0, "workflow-architect")
        evidence.write_text(json.dumps(seen))
        observed_plan = workflow.inspect_record(self.root, evidence, route, brief["review_target"])
        self.assertTrue(observed_plan["routed"])
        seen["skills"].append("fictional")
        evidence.write_text(json.dumps(seen))
        self.assertFalse(self.check(*observed)["observed"]["routed"])
        (self.src / "Cart.tsx").write_text("other")
        self.assertIn("target", self.check(*observed, code=2)["reason"])
        self.assertFalse((self.root / ".git/unexpected").exists())

    def test_advice_flags_do_not_change_real_verification(self):
        for flags in (["--intent", "discuss"], ["--high-risk"], ["--part", "src/a.py"],
                      ["--observations", "other.json"]):
            self.assertEqual(self.check(*flags, code=2)["status"], "skipped")
        self.assertFalse((self.root / ".git/unexpected").exists())

    def test_verifier_uses_fresh_source_even_with_same_size_and_mtime(self):
        # A timestamp-only cache would run the original assertion against the wrong code.
        shutil.copy(ROOT / "scripts/verify.sh", self.root / "scripts")
        self.script(self.root / "scripts/test-hooks.sh", "exit 0")
        hooks = self.root / "plugins/vibecode-harness/hooks"
        hooks.mkdir(parents=True)
        (hooks / "verification.py").write_text("value = 1\n")
        (hooks / "turn_state.py").touch()
        tests = self.root / "tests"
        tests.mkdir()
        (tests / "test_change.py").write_text("""
import importlib.util
import os
import sys
import unittest
from pathlib import Path

class FreshSource(unittest.TestCase):
    def test_source(self):
        path = (Path.cwd().parent / "plugins/vibecode-harness/hooks/verification.py")
        cache = Path(importlib.util.cache_from_source(str(path)))
        self.assertTrue(cache.is_file())
        Path("../.git/cache-dir").write_text(sys.pycache_prefix)
        stamp = path.stat().st_mtime_ns
        path.write_text("value = 2\\n")
        os.utime(path, ns=(stamp, stamp))
        sys.path.insert(0, str(path.parent))
        import verification
        self.assertEqual(verification.value, 2)
""")
        result = subprocess.run(["./scripts/verify.sh"], cwd=self.root, capture_output=True,
                                text=True, env=self.env, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        cache = Path((self.root / ".git/cache-dir").read_text())
        self.assertFalse(cache.exists())
        self.assertFalse((hooks / "__pycache__").exists())
