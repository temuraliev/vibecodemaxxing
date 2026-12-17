"""Verify that the first model sees distinct parts of a compound question."""

import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


class RadarQuestion(unittest.TestCase):
    def test_two_questions_are_tracked_separately(self):
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        spec = importlib.util.spec_from_file_location("hype", scripts / "tg-hype-bot.py")
        bot = importlib.util.module_from_spec(spec)
        with patch.object(sys, "path", [str(scripts), *sys.path]):
            spec.loader.exec_module(bot)
        question = "API показывает клики и бесплатна ли выгрузка?"
        prompt = bot.build_agent_prompt(8, question, None)
        prefix = "Части запроса в JSON: "
        parts = [json.loads(line[len(prefix):]) for line in prompt.splitlines()
                 if line.startswith(prefix)]
        assert parts == [["API показывает клики", "бесплатна ли выгрузка?"]], "separate-cost-question"
        self.assertIn(question, prompt)
