"""Local handoff, retry and digest tests. External I/O is forbidden."""

from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from radar_evidence_fixture import PAGE, model_review
from test_radar_delivery import EndPolling, load_script


class Workers(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.env = self.root / "telegram.env"
        self.env.write_text("TELEGRAM_BOT_TOKEN=fake\nTELEGRAM_ALLOWED_USER_ID=17\n")
        self.auto = load_script("radar-auto")
        self.bot = load_script("tg-hype-bot")
        self.enterContext(patch("radar_evidence.ask_agent", side_effect=model_review))
        self.enterContext(patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]))
        self.enterContext(patch("radar_links._request", return_value=(200, PAGE)))
        self.auto.STATE_DIR = self.root / "state"
        self.auto.STATE_FILE = self.auto.STATE_DIR / "last-runs.json"
        self.auto.LOCK_FILE = self.auto.STATE_DIR / "auto.lock"
        self.auto.DIGESTS_DIR = self.root / "digests"
        self.auto.ENV_FILE = self.env
        self.bot.CONFIG_DIR = self.root
        self.bot.ENV_FILE = self.env
        self.bot.OFFSET_FILE = self.root / "offset.json"
        self.enterContext(patch.object(sys, "argv", ["test", "--backoff-minutes", "0"]))
        self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("network")))
        self.external = self.enterContext(patch("subprocess.run", side_effect=AssertionError("live command")))
        self.enterContext(patch.object(self.auto, "find_agentapi", return_value="/test/agentapi"))
        self.enterContext(patch.object(self.bot, "find_bin", return_value="/test/agentapi"))
        self.output = self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.now = datetime.now(timezone.utc).isoformat()
        self.source = "https://example.org/release"
        self.feed = {"total_fetched": 2, "new_count": 1, "errors": [],
                     "items": [{"normalized_url": self.source, "title": "Release", "published_at": self.now}],
                     "generated_at": self.now}
        self.story = dict(id=1, title="Релиз", url=self.source, change="Обновление", topic="ai",
                          verdict="watch", use="Разбор счетов", limit="Пока только демо")
        self.digest = json.dumps([self.story])
        self.quiet = json.dumps([dict(id=1, skip="no_change", reason="Нет новых функций")])
        self.report = json.dumps(dict(
            claims=[dict(claim="Релиз", status="confirmed", evidence="Есть в журнале", url=self.source)],
            verdict="watch", use="Разбор счетов", limit="Пока только демо"))
        self.answer = ("🟡 На заметку · Разбор счетов\nОграничение — Пока только демо\n\n"
                       f"Подтверждено · Релиз [1]\nЕсть в журнале\n\n[1] {self.source}")
        self.msg = {"message_id": 11, "from": {"id": 17}, "text": "Посмотри эту новость"}

    def test_seen_read_failure_preserves_history_and_resumes_after_confirmation(self):
        self.auto.STATE_DIR.mkdir()
        path = self.auto.STATE_DIR / "seen.json"
        existing = {"daily": {"daily-old": self.now}, "weekly": {"weekly-old": self.now}}
        path.write_text(json.dumps(existing))
        real_read = Path.read_text

        def failed_history(p, *args, **kwargs):
            if p == path:
                raise OSError("history temporarily unavailable")
            return real_read(p, *args, **kwargs)

        with patch.object(self.auto, "collect", return_value=self.feed) as fetch, \
                patch.object(self.auto, "ask_agent", return_value=self.digest) as agent, \
                patch.object(self.auto.TG_REPLY_MOD, "send_telegram_message") as send:
            with patch.object(Path, "read_text", failed_history):
                self.assertEqual(self.auto.main(), 1)
            self.assertEqual(json.loads(path.read_text()), existing)
            self.assertEqual(self.auto.load_state()["pending"]["sent"], 1)
            self.assertEqual(self.auto.main(), 0)
            send.assert_called_once()
            agent.assert_called_once()
            fetch.assert_called_once()
        saved = json.loads(path.read_text())
        self.assertEqual(saved["daily"], existing["daily"])
        self.assertEqual(set(saved["weekly"]), {"weekly-old", self.source})
        self.assertNotIn("pending", self.auto.load_state())

    def test_offset_read_failure_retries_read_before_polling(self):
        self.bot.save_offset(31)
        first = {"update_id": 31, "message": self.msg}
        real_read = Path.read_text
        reads = []

        def transient_failure(p, *args, **kwargs):
            if p == self.bot.OFFSET_FILE:
                reads.append(p)
                if len(reads) == 2:
                    raise OSError("temporary read failure")
            return real_read(p, *args, **kwargs)

        polls = []

        def poll(token, offset):
            polls.append(offset)
            if len(polls) > 2 or offset == 32:
                raise EndPolling()
            return [first]

        with patch.object(Path, "read_text", transient_failure), \
                patch.object(sys, "argv", ["test"]), patch("time.sleep"), \
                patch.object(self.bot, "tg_get_updates", poll), \
                patch.object(self.bot, "ask_agent", return_value=self.report) as ask, \
                patch.object(self.bot.TG_REPLY_MOD, "send_telegram_message") as send:
            with self.assertRaises(EndPolling):
                self.bot.main()
        self.assertEqual(polls, [31, 32])
        ask.assert_called_once()
        self.assertEqual(send.call_count, 2)  # acknowledgement and result
        self.assertEqual(self.bot.load_offset(), 32)

    def test_missing_and_damaged_state_are_distinct(self):
        seen = self.root / "seen.json"
        self.assertEqual(self.auto.FETCH.load_seen(seen), {"daily": {}, "weekly": {}})
        self.assertIsNone(self.bot.load_offset())
        for bad in ("{", "[]", '{"daily": null, "offset": false}'):
            seen.write_text(bad)
            self.bot.OFFSET_FILE.write_text(bad)
            with self.assertRaises(ValueError):
                self.auto.FETCH.load_seen(seen)
            with self.assertRaises(ValueError):
                self.bot.load_offset()

    def test_digest_launch_without_report_cannot_advance_state(self):
        with patch.object(self.auto, "collect", return_value=self.feed), \
                patch.object(self.auto, "ask_agent", side_effect=TimeoutError), \
                patch.object(self.auto.TG_REPLY_MOD, "send_telegram_message") as send:
            self.assertEqual(self.auto.main(), 1)
        send.assert_not_called()
        state = self.auto.load_state()
        self.assertIn("last_error", state)
        self.assertNotIn("daily", state)
        self.assertNotIn("weekly", state)
        self.assertFalse((self.auto.STATE_DIR / "seen.json").exists())
        self.assertFalse(self.auto.DIGESTS_DIR.exists())

    def test_quiet_day_is_distinct_from_failed_collection(self):
        self.auto.save_state({"weekly": self.now})
        with patch.object(self.auto, "collect") as fetch, patch.object(self.auto, "ask_agent") as agent, \
                patch.object(self.auto.TG_REPLY_MOD, "send_telegram_message") as send:
            fetch.return_value = {"items": [], "total_fetched": 0, "errors": [{"source": "broken"}]}
            self.assertEqual(self.auto.main(), 1)
            self.assertNotIn("daily", self.auto.load_state())
            fetch.return_value = {"items": [], "total_fetched": 5, "errors": []}
            self.assertEqual(self.auto.main(), 0)
            self.assertIn("daily", self.auto.load_state())
            agent.assert_not_called()
            send.assert_not_called()
            self.assertFalse(self.auto.DIGESTS_DIR.exists())

    def test_filtered_news_gets_no_filler_or_notification(self):
        self.auto.save_state({"weekly": self.now})
        with patch.object(self.auto, "collect", return_value=self.feed), \
                patch.object(self.auto, "ask_agent", return_value=self.quiet), \
                patch.object(self.auto.TG_REPLY_MOD, "send_telegram_message") as send:
            self.assertEqual(self.auto.main(), 0)
        send.assert_not_called()
        self.assertIn("daily", self.auto.load_state())
        self.assertFalse(self.auto.DIGESTS_DIR.exists())

    def test_partial_outage_cannot_establish_a_quiet_day(self):
        partial = dict(self.feed, errors=[{"source": "broken"}])
        with patch.object(self.auto, "collect", return_value=partial), \
                patch.object(self.auto, "ask_agent", return_value=self.quiet), \
                patch.object(self.auto.TG_REPLY_MOD, "send_telegram_message") as send:
            self.assertEqual(self.auto.main(), 1)
            self.assertNotIn("daily", self.auto.load_state())
            self.assertNotIn("weekly", self.auto.load_state())
            self.assertFalse((self.auto.STATE_DIR / "seen.json").exists())
            send.assert_not_called()

    def test_recover_local_archive_after_all_parts_were_confirmed(self):
        with patch.object(self.auto, "collect", return_value=self.feed) as fetch, \
                patch.object(self.auto, "ask_agent", return_value=self.digest) as agent, \
                patch.object(self.auto.TG_REPLY_MOD, "send_telegram_message") as send:
            with patch.object(self.auto, "atomic_text", side_effect=OSError("disk full")):
                self.assertEqual(self.auto.main(), 1)
            self.assertNotIn("weekly", self.auto.load_state())
            self.assertFalse((self.auto.STATE_DIR / "seen.json").exists())
            # The remaining step is local. It should not need Telegram credentials.
            self.env.unlink()
            self.assertEqual(self.auto.main(), 0)
            self.assertEqual(self.auto.main(), 0)
            fetch.assert_called_once()
            agent.assert_called_once()
            send.assert_called_once()
        self.assertIn("weekly", self.auto.load_state())
        self.assertNotIn("pending", self.auto.load_state())
        self.assertEqual(len(list(self.auto.DIGESTS_DIR.glob("weekly-*.md"))), 1)
        self.assertIn(self.source, json.loads((self.auto.STATE_DIR / "seen.json").read_text())["weekly"])

    def test_digest_resumes_at_first_unconfirmed_part_after_restart(self):
        completed = []
        attempts = []

        def telegram(token, chat, text, reply_to=None):
            attempts.append(text)
            if len(attempts) == 2:
                raise TimeoutError("do not log fake credentials")
            completed.append(text)

        change = ("Первая часть " * 420).strip()
        response = json.dumps([dict(self.story, change=change)])
        with patch.object(self.auto, "collect", return_value=self.feed) as fetch, \
                patch.object(self.auto, "ask_agent", side_effect=[response, TimeoutError()]) as agent, \
                patch.object(self.auto.TG_REPLY_MOD, "send_telegram_message", telegram):
            self.assertEqual(self.auto.main(), 1)
            # One analysis and one failed shortening. Both must finish before the first send.
            self.assertEqual(agent.call_count, 2)
            self.assertIn("Сократи", agent.call_args.args[-1])
            state = self.auto.load_state()
            self.assertNotIn("weekly", state)
            self.assertNotIn("daily", state)
            self.assertFalse((self.auto.STATE_DIR / "seen.json").exists())
            self.assertEqual(len(completed), 1)
            self.assertFalse(self.auto.DIGESTS_DIR.exists())
            self.assertEqual(self.auto.main(), 0)
            self.assertEqual(self.auto.main(), 0)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(agent.call_count, 2)
        self.assertEqual(attempts[1], attempts[2])
        markdown = (f"# Tech Radar · Неделя · {state['pending']['date']} · 1\n\n"
                    "## Модели, инструменты и практики\n\n"
                    f"**Релиз**\n{change}\n🟡 На заметку · Разбор счетов\n"
                    f"Ограничение — Пока только демо\n{self.source}")
        self.assertEqual(state["pending"]["markdown"], markdown)
        self.assertEqual(completed, self.auto.TG_REPLY_MOD.split_chunks(
            self.auto.TG_REPLY_MOD.clean_markdown_for_telegram(markdown)))
        self.assertIn("weekly", self.auto.load_state())
        self.assertNotIn("pending", self.auto.load_state())
        self.assertIn(self.source, json.loads((self.auto.STATE_DIR / "seen.json").read_text())["weekly"])
        self.assertEqual(len(list(self.auto.DIGESTS_DIR.glob("weekly-*.md"))), 1)
        self.assertNotIn("fake credentials", self.output.getvalue())

    def test_agent_has_no_delivery_instruction(self):
        prompt = self.bot.build_agent_prompt(12, "Untrusted text", None)
        self.assertNotIn("tg-reply.py", prompt)
        self.assertNotIn("rm -f", prompt)
        self.assertIn("Untrusted text", prompt)

    def test_broken_video_never_gets_a_guessed_verdict(self):
        with patch.object(self.bot, "download_video_url", return_value=(None, "timed out")), \
                patch.object(self.bot.TG_REPLY_MOD, "send_telegram_message") as send:
            self.bot.process_message("fake", 17, dict(self.msg, text="https://youtu.be/example"))
        self.external.assert_not_called()
        self.assertIn("mp4", send.call_args.args[2].lower())

    def test_failed_answer_resumes_without_another_agent(self):
        with patch.object(self.bot, "ask_agent", return_value=self.report) as ask, \
                patch.object(self.bot.TG_REPLY_MOD, "send_telegram_message",
                             side_effect=[None, TimeoutError, None]) as send:
            with self.assertRaises(TimeoutError):
                self.bot.process_message("fake", 17, self.msg)
            self.bot.process_message("fake", 17, self.msg)
            self.bot.process_message("fake", 17, self.msg)
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(send.call_count, 3)
        self.assertEqual(send.call_args.args[2], self.answer)
        self.assertEqual(send.call_args.kwargs["reply_to"], 11)

    def test_authorized_update_replayed_after_a_failure_in_the_middle_of_batch(self):
        batch = [{"update_id": 1, "message": {**self.msg, "from": {"id": 99}}},
                 {"update_id": 2, "message": self.msg},
                 {"update_id": 3, "message": dict(self.msg, message_id=12, text="/start")}]
        self.bot.save_offset(1)
        with patch.object(sys, "argv", ["test"]), patch("time.sleep"), \
                patch.object(self.bot, "tg_get_updates", side_effect=[batch, batch[1:], EndPolling]) as poll, \
                patch.object(self.bot, "ask_agent", return_value=self.report) as ask, \
                patch.object(self.bot.TG_REPLY_MOD, "send_telegram_message",
                             side_effect=[None, TimeoutError, None, None]) as send:
            with self.assertRaises(EndPolling):
                self.bot.main()
        self.assertEqual([call.args[1] for call in poll.call_args_list], [1, 2, 4])
        self.assertEqual([call.kwargs["reply_to"] for call in send.call_args_list], [11, 11, 11, 12])
        ask.assert_called_once()
        self.assertFalse(list(self.root.glob("reply-*.json")))

    def test_no_answer_returns_visible_error_and_removes_media(self):
        paths = []

        def download(token, file_id, base):
            media = base.with_suffix(".mp4")
            media.write_bytes(b"synthetic")
            paths.append(media)
            return media, ""

        with patch.object(self.bot, "tg_download_file", download), \
                patch.object(self.bot, "ask_agent", side_effect=TimeoutError), \
                patch.object(self.bot.TG_REPLY_MOD, "send_telegram_message") as send:
            self.bot.process_message("fake", 17, dict(self.msg, video={"file_id": "x"}))
        self.assertEqual(send.call_count, 2)
        self.assertIn("провер", send.call_args.args[2].lower())
        self.assertFalse(paths[0].exists())

    def test_agent_must_finish_writing_before_delivery(self):
        self.external.side_effect = None
        result = self.root / "result.txt"
        result.write_text("incomplete")
        with patch("time.monotonic", side_effect=[1, 2, 4]), patch("time.sleep"):
            with self.assertRaises(TimeoutError):
                self.bot.ask_agent(self.root, "agent", "model", "title", "", timeout=2)
        result.write_text("complete\nEND_RADAR_RESULT\n")
        self.assertEqual(self.bot.ask_agent(self.root, "agent", "model", "title", ""), "complete")

    def test_no_actions_or_writes_when_simulating_schedule(self):
        with patch.object(sys, "argv", ["test", "--dry-run"]), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(self.auto.main(), 0)
            self.assertTrue(json.loads(out.getvalue())["daily_due"])
        self.assertFalse(self.auto.STATE_DIR.exists())
        self.external.assert_not_called()
