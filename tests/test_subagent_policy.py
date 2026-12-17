"""The coordinator applies the standing rule. Hook payloads must never grant powers."""

from pathlib import Path
import sys
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/vibecode-harness"
sys.path.insert(0, str(PLUGIN / "hooks"))
import workflow


class SubagentPolicy(unittest.TestCase):
    def test_suggestions_defer_to_policy_in_both_protocols_including_design_resume(self):
        for prompt in ("Добавь фильтр по марке", "Создай новый экран", "Обсудим новую корзину"):
            for event in (dict(hook_event_name="UserPromptSubmit", prompt=prompt),
                          dict(hookEventName="PreInvocation", userMessage=prompt)):
                with self.subTest(event=event), patch.object(workflow, "continues_design", return_value=True):
                    hint = workflow.suggest(event)
                    self.assertIn("AGENTS.md", hint)
                    self.assertIn("grants no permissions", hint)
                    self.assertNotIn("No authorization to start agents", hint)
                    self.assertNotIn(prompt, hint)

    def test_qa_is_independent_of_parallel_implementation_and_hints_are_read_only(self):
        route = workflow.plan("feature", high=True)
        self.assertEqual(route["team"]["parallel"], "single")
        self.assertEqual(route["team"]["reviewer"], "independent")
        self.assertLess(route["steps"].index("spec-review"), route["steps"].index("implement"))
        self.assertIn("independent", route["steps"])
        self.assertFalse(route["delegated"])
        self.assertFalse(workflow.plan("discuss")["edits"])

    def test_global_rule_separates_subagents_from_external_actions_and_private_history(self):
        rules = (PLUGIN / "rules/AGENTS.md").read_text()
        section = rules.split("## 9.", 1)[1].split("## 10.", 1)[0].lower()
        for term in ("во всех проектах", "запускай нужных субагентов", "без отдельного согласования",
                     "историю чата", "личную память", "секреты", "независим", "по явному поручению"):
            self.assertIn(term, section)
        self.assertNotIn("запускай других агентов, публикуй", section)
        qa = tomllib.loads((ROOT / ".codex/agents/qa_engineer.toml").read_text())["developer_instructions"]
        self.assertIn("Только чтение", qa)
        self.assertIn("не делегируй", qa)
        self.assertNotIn("требует отдельного разрешения", qa)
        for path, old in {
            "agents/workflow_architect.md": "and explicit user permission",
            "agents/qa_engineer.md": "нужны поручение владельца",
            "quality.md": "Не запускай проверяющего без разрешения",
            "skills/diff-review/SKILL.md": "Delegation and opening chats require",
            "skills/diff-review/references/evidence.md": "Создание отдельного агента требует поручения",
        }.items():
            with self.subTest(path=path):
                self.assertNotIn(old, (PLUGIN / path).read_text())
