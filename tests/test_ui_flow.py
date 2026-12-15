"""Reproduce the gap between the design instructions and both hook protocols."""
import unittest

import test_progress


class DesignContract(unittest.TestCase):
    def test_creation_starts_with_design_and_can_read_local_inputs(self):
        mismatches = []
        for codex in (True, False):
            case = test_progress.ProgressTests("test_choice_before_any_code")
            self.addCleanup(case.doCleanups)
            case.setUp()
            case.client(codex)
            tools = test_progress.HOOKS.parent / "tools"
            prompts = ("Создай новый сайт компьютерного клуба", "Сделай лендинг для клуба",
                       "Создай Telegram Mini App для бронирования", "Добавь страницу бронирования",
                       "Сделай новый экран выбора места")
            for index, prompt in enumerate(prompts):
                case.chat = "creation-" + str(index)
                message = case.ask(prompt)
                if "wf-" not in message or not case.write():
                    mismatches.append((case.shell, prompt))
            for command in (f"python3 -B {tools}/visual.py list",
                            f'python3 -IB {tools}/design.py style "Swiss grid" --limit 2'):
                if case.bash(command):
                    mismatches.append((case.shell, command))
        assert not mismatches, f"design-contract-8 {mismatches}"
