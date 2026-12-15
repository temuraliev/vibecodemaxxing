"""Neighbouring prompts outside the fixed replay set."""
import unittest

from test_harness import verification

workflow = verification.workflow


class RouteBoundaries(unittest.TestCase):
    def events(self, prompt):
        yield dict(hook_event_name="UserPromptSubmit", prompt=prompt)
        yield dict(hookEventName="PreInvocation", lastUserInput=prompt)

    def test_one_doc_typo_and_mixed_requests(self):
        for prompt in ("Исправь только опечатку в README.md", "В README исправь опечатку.",
                       "Поправь опечатку в документации", "Fix a typo in the readme."):
            for event in self.events(prompt):
                self.assertEqual(workflow.request(event), ("docs-edit", False, False, False), prompt)
        for prompt in ("Исправь опечатку в инструкции и расчёт цены", "Исправь ошибку доступа в API",
                       "Исправь опечатку в README. Измени формулу скидки."):
            for event in self.events(prompt):
                self.assertEqual(workflow.request(event)[:2], ("fix", True), prompt)

    def test_drawing_another_screen_and_instrumenting_existing_ones(self):
        for prompt in ("Создай список машин и экран подробностей", "Сделай два экрана для выбора мест",
                       "Build two screens for the dashboard", "Создай страницу записи и страницу выдачи"):
            for event in self.events(prompt):
                self.assertEqual(workflow.request(event)[0], "new-ui", prompt)
                self.assertTrue(workflow.multiple_screens(event), prompt)
        for prompt in ("Добавь аналитику на сайт и страницу покупки", "Добавь тесты на каталог и страницу машины",
                       "Сделай отчёт про каталог и страницу машины"):
            for event in self.events(prompt):
                self.assertNotEqual(workflow.request(event)[0], "new-ui", prompt)

    def test_approval_scope(self):
        same = "Добавь страницу описания в рамках текущей задачи по утверждённому эталону"
        for event in self.events(same):
            self.assertTrue(workflow.continues_design(event))
        for prompt in (same + " и создай новый сайт", same.replace("описания", "оплаты"),
                       same + ". Затем добавь экран другой задачи", "«" + same + "»",
                       same.replace("текущей", "другой"), same.replace("по утверждённому", "по новому")):
            for event in self.events(prompt):
                self.assertFalse(workflow.continues_design(event), prompt)
