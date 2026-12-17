"""Run the Antigravity boundary against an offline CLI and public test fixtures."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_radar_delivery import load_script
from test_radar_editor import article, feed
from radar_evidence_fixture import PAGE


MODEL = "gemini-4-neon-high"


class HeadlessAnalyst(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.auto = load_script("radar-auto")
        self.bot = load_script("tg-hype-bot")
        self.auto.STATE_DIR = self.root / "state"
        self.auto.STATE_FILE = self.auto.STATE_DIR / "last-runs.json"
        self.auto.LOCK_FILE = self.auto.STATE_DIR / "auto.lock"
        self.auto.DIGESTS_DIR = self.root / "digests"
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.root), "PATH": str(self.root),
                                                 "TELEGRAM_BOT_TOKEN": "fixture-only"}, clear=True))
        self.legacy = self.root / "agentapi"
        self.cli = self.root / "agy"
        self.legacy.write_text("#!/bin/sh\nexit 99\n")
        self.legacy.chmod(0o700)
        self.enterContext(patch.object(self.auto.TG_REPLY_MOD, "send_telegram_message",
                                       side_effect=AssertionError("unexpected delivery")))
        self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("network")))
        self.enterContext(patch("radar_links._request", return_value=(200, PAGE)))
        self.enterContext(patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]))
        self.install_cli("{}")

    def install_cli(self, body):
        self.cli.write_text(f"#!{sys.executable} -B\n" + """\
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
assert 'TELEGRAM_BOT_TOKEN' not in os.environ
assert 'ANTIGRAVITY_LS_ADDRESS' not in os.environ
assert not any('private-input' in arg for arg in args)
if args == ['login', '--status']:
    sys.exit(0)
assert args[args.index('--model')+1] == 'gemini-4-neon-high'
assert '--print' in args and '--disable-slash-commands' in args
assert '--dangerously-skip-permissions' not in args
assert args[args.index('--output-format')+1] == 'json'
assert args[args.index('--mode')+1] == 'plan'
rules = json.loads(args[args.index('--settings')+1])['permissions']
assert {'command(*)','mcp(*)','write_file(*)'}.issubset(rules['deny'])
assert sys.stdin.read() == ''
request = Path('request.txt')
assert request.is_file() and request.stat().st_mode & 0o077 == 0
assert not Path('.git').exists()
""" + body + "\n")
        self.cli.chmod(0o700)

    def test_selects_live_session_or_standalone_without_a_model_fallback(self):
        self.assertEqual(self.auto.find_agentapi(), str(self.cli))
        with patch.dict(os.environ, {"ANTIGRAVITY_LS_ADDRESS": "active"}):
            self.assertEqual(self.auto.find_agentapi(), str(self.legacy))
        self.cli.chmod(0o600)
        self.assertIsNone(self.auto.find_agentapi())
        self.assertIn("недоступен", self.bot.analyze("fake", 2, "message", None))

    def test_full_batch_checks_exact_ids_and_reviews_in_separate_directory(self):
        decisions = [article(1)] + [dict(id=i, skip="irrelevant", reason="Вне темы.") for i in range(2, 17)]
        self.enterContext(patch.object(self.auto, "collect", return_value=feed(16)))
        audit = dict(checks=[dict(id=1, relation="confirmed", quote=PAGE)], coverage=[], advice_supported=True)
        for last in (15, 16):
            decisions[-1]["id"] = last
            self.install_cli(f"""
if Path('sources.json').exists():
    assert len(json.loads(Path('sources.json').read_text())['items']) == 16
    answer = {decisions!r}
else:
    data = json.loads(Path('evidence.json').read_text())
    assert data['entries'][0]['id'] == 1
    assert 'read_url(*)' in rules['deny']
    answer = {audit!r}
print(json.dumps(dict(status='SUCCESS', response=json.dumps(answer))))
""")
            if last == 15:
                with self.assertRaisesRegex(ValueError, "repeated candidate"):
                    self.auto.make_digest("daily", MODEL, "2026-12-15")
            else:
                text, urls = self.auto.make_digest("daily", MODEL, "2026-12-15")
                self.assertIn(article(1)["title"], text)
                self.assertEqual(len(urls), 16)
        self.assertFalse(self.auto.STATE_DIR.exists())

    def test_bot_uses_same_read_only_client_without_command_line_question(self):
        self.install_cli("""
assert 'private-input' in request.read_text()
print(json.dumps(dict(status='SUCCESS', response='MEDIA_UNAVAILABLE')))
""")
        self.assertIn("Не удалось изучить", self.bot.analyze("fake", 1, "private-input", None))

    def test_media_review_can_read_only_its_private_copy(self):
        media = self.root / "sample.mp4"
        media.write_bytes(b"synthetic")
        self.install_cli("""
media = Path.cwd() / 'sample.mp4'
assert str(media) in request.read_text() and media.read_bytes() == b'synthetic'
assert 'read_url(*)' in rules['deny']
print(json.dumps(dict(status='SUCCESS', response=str(media))))
""")
        verify = self.bot.reviewer(str(self.cli), MODEL, "review", media)
        path = Path(verify({"entries": []}))
        self.assertNotEqual(path, media)
        self.assertFalse(path.exists())
        self.assertEqual(media.read_bytes(), b"synthetic")

    def test_only_standalone_digest_analysis_gets_more_time_by_default(self):
        for kind, explicit, expected in (("analysis", None, 900), ("review", None, 600),
                                         ("short", None, 600), ("personal", None, 600),
                                         ("analysis", 600, 600), ("analysis", 12, 12)):
            with self.subTest(kind=kind, explicit=explicit):
                folder = self.root / (kind + str(explicit) if explicit is not None else kind)
                folder.mkdir()
                if kind in {"analysis", "review"}:
                    (folder / ("sources.json" if kind == "analysis" else "evidence.json")).write_text("{}")
                args = () if explicit is None else (explicit,)
                ok = subprocess.CompletedProcess([], 0, '{"status":"SUCCESS","response":"[]"}')
                with patch("subprocess.run", return_value=ok) as run:
                    self.auto.ask_agent(folder, str(self.cli), MODEL, "news", "private-input", *args)
                cmd = run.call_args.args[0]
                self.assertEqual(cmd[cmd.index("--print-timeout") + 1], f"{expected}s")
                self.assertEqual(run.call_args.kwargs["timeout"], expected + 10)
                self.assertEqual(run.call_args_list[0].kwargs["timeout"], 30)

    def test_editor_bridge_keeps_its_original_deadline_for_a_digest(self):
        (self.root / "sources.json").write_text("{}")
        with patch("subprocess.run") as run, patch("time.monotonic", side_effect=[1, 601]), \
                self.assertRaises(TimeoutError):
            self.auto.ask_agent(self.root, str(self.legacy), MODEL, "news", "private-input")
        self.assertEqual(run.call_args.args[0][1], "new-conversation")

    def test_timeout_removes_prompt_and_does_not_dispatch_again(self):
        with patch("subprocess.run", side_effect=[subprocess.CompletedProcess([], 0),
                                                  subprocess.TimeoutExpired(["agy"], 10)]) as run:
            with self.assertRaises(subprocess.TimeoutExpired):
                self.auto.ask_agent(self.root, str(self.cli), MODEL, "title", "private-input", timeout=10)
        self.assertEqual(run.call_count, 2)
        self.assertFalse((self.root / "request.txt").exists())

    def test_non_success_or_missing_output_never_becomes_a_draft(self):
        for raw in ("", "{}", "[]", "{", '{"status":"SUCCESS","response":"  "}',
                    '{"status":"WAITING","response":"[]"}', '{"status":"ERROR","response":"[]"}',
                    '{"status":"SUCCESS","response":"[]","error":"failure"}'):
            with self.subTest(raw=raw):
                self.install_cli(f"print({raw!r})")
                with tempfile.TemporaryDirectory() as work, self.assertRaises((ValueError, RuntimeError)):
                    self.auto.ask_agent(Path(work), str(self.cli), MODEL, "title", "private-input")

    def test_expired_login_leaves_delivery_and_history_untouched(self):
        self.cli.write_text("#!/bin/sh\nexit 1\n")
        self.enterContext(patch.object(self.auto, "collect", return_value=feed(1)))
        self.enterContext(patch.object(sys, "argv", ["test"]))
        self.assertEqual(self.auto.main(), 1)
        self.assertEqual(set(self.auto.load_state()), {"last_error"})
        self.assertFalse((self.auto.STATE_DIR / "seen.json").exists())
        self.assertFalse(self.auto.DIGESTS_DIR.exists())
