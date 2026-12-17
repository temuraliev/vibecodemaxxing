"""Offline regressions for the personal bot. No live Telegram, news or agents."""

import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
        spec.loader.exec_module(module)
    return module


class EndPolling(BaseException):
    """Stop the daemon after the expected polls, without catching real errors."""


class RadarDelivery(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.root = Path(private.name)
        self.bot = load_script("tg-hype-bot")
        self.bot.CONFIG_DIR = self.root
        self.bot.OFFSET_FILE = self.root / "offset.json"
        self.bot.ENV_FILE = self.root / "telegram.env"
        self.bot.ENV_FILE.write_text("TELEGRAM_BOT_TOKEN=fake\nTELEGRAM_ALLOWED_USER_ID=17\n")
        self.enterContext(patch.object(sys, "argv", ["test"]))
        self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("network")))
        self.enterContext(patch("subprocess.run", side_effect=AssertionError("external command")))
        self.enterContext(patch("time.sleep"))
        self.enterContext(patch("sys.stderr", new_callable=io.StringIO))

    def test_failed_update_precedes_the_next_offset(self):
        batch = [{"update_id": n, "message": {"message_id": n, "from": {"id": 17},
                                             "text": "test"}} for n in (31, 32)]
        offsets, processed = [], []

        def updates(token, offset):
            offsets.append(offset)
            if len(offsets) == 3:
                raise EndPolling()
            return [item for item in batch if item["update_id"] >= offset]

        def process(token, chat_id, msg):
            processed.append(msg["message_id"])
            if len(processed) == 1:
                raise TimeoutError("simulated failure")

        self.bot.save_offset(31)
        with patch.object(self.bot, "tg_get_updates", updates), \
                patch.object(self.bot, "process_message", process), self.assertRaises(EndPolling):
            self.bot.main()
        assert offsets == [31, 31, 33], "radar-offset-on-success"
        self.assertEqual(processed, [31, 31, 32])
        self.assertEqual(self.bot.load_offset(), 33)
