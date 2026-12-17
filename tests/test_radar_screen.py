"""Exercise local selection at the collector, editor and delivery boundaries, offline."""

from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_radar_delivery import load_script
from test_radar_editor import article
from radar_evidence_fixture import PAGE, model_review


NOW = datetime(2026, 12, 16, 10, tzinfo=timezone.utc)
START = NOW - timedelta(hours=36)


def candidate(i=1, **change):
    url = f"https://github.com/example/project-{i}"
    return dict(dict(url=url, normalized_url=url, title="Example project", snippet="Tool for Windows",
                     source_type="github_repo", source_id="github_search",
                     published_at=(NOW - timedelta(days=3)).isoformat()), **change)


def social(text, i=1, **change):
    return candidate(i, source_type="social_reference", source_id="x",
                     title="X · " + text, snippet=text, published_at=None,
                     discovered_via=[dict(source="Newsletter", date=NOW.isoformat())], **change)


class Screening(unittest.TestCase):
    def setUp(self):
        self.auto = load_script("radar-auto")
        self.fetch = self.auto.FETCH
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.auto.STATE_DIR = self.root / "state"
        self.auto.STATE_FILE = self.auto.STATE_DIR / "last-runs.json"
        self.auto.LOCK_FILE = self.auto.STATE_DIR / "auto.lock"
        self.auto.DIGESTS_DIR = self.root / "issues"
        self.enterContext(patch.object(self.auto, "find_agentapi", return_value="/test/agent"))
        self.ask = self.enterContext(patch.object(self.auto, "ask_agent",
                                                 side_effect=AssertionError("unexpected analysis")))
        self.review = self.enterContext(patch("radar_evidence.ask_agent", side_effect=model_review))
        self.enterContext(patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]))
        self.enterContext(patch("radar_links._request", return_value=(200, PAGE)))
        self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("network")))
        self.enterContext(patch("subprocess.run", side_effect=AssertionError("external command")))
        self.enterContext(patch.object(self.auto.TG_REPLY_MOD, "send_telegram_message",
                                       side_effect=AssertionError("send")))

    def issue(self, items, *, errors=None, mode="daily", **kwargs):
        data = dict(generated_at=NOW.isoformat(), items=items, errors=errors or [])
        with patch.object(self.auto, "collect", return_value=data):
            return self.auto.make_digest(mode, "fake", "2026-12-16", **kwargs)

    def test_prefilter_before_batches_keeps_original_ids_and_source_checks(self):
        feed = [candidate(i, published_at=NOW.isoformat()) for i in range(1, 19)]
        feed[0] = candidate(1)
        feed[8] = social("Teaser and livestream. Tune in for the big reveal!", 9)
        calls = []

        def analyst(directory, *args):
            ids = [row["id"] for row in json.loads((directory / "sources.json").read_text())["items"]]
            calls.append(ids)
            return json.dumps([article(i) for i in ids])
        self.ask.side_effect = analyst
        text, urls = self.issue(feed)
        expected = [i for i in range(1, 19) if i not in (1, 9)]
        self.assertEqual(calls, [expected])
        self.assertEqual(urls, [feed[i-1]["normalized_url"] for i in expected])
        self.assertEqual(text.count("Материал №"), 16)
        self.review.assert_called_once()

    def test_history_is_not_poisoned_or_sent_on_quiet_or_incomplete_collection(self):
        data = dict(generated_at=NOW.isoformat(), items=[candidate(published_at="2025-01-01T00:00:00Z")],
                    errors=[{"error": "timeout"}])
        with patch.object(sys, "argv", ["test", "--backoff-minutes", "0"]), \
                patch.object(self.auto, "collect", return_value=data), patch("sys.stderr", io.StringIO()):
            self.assertEqual(self.auto.main(), 1)
            self.assertNotIn("weekly", self.auto.load_state())
            data["errors"] = []
            self.assertEqual(self.auto.main(), 0)
        self.assertIn("weekly", self.auto.load_state())
        self.assertFalse((self.auto.STATE_DIR / "seen.json").exists())
        self.assertFalse(self.auto.DIGESTS_DIR.exists())
        self.ask.assert_not_called()

    def test_window_is_per_issue_and_new_events_can_reenter(self):
        old = candidate()
        self.assertEqual(self.issue([old]), ("", []))
        self.ask.side_effect = None
        self.ask.return_value = json.dumps([article(1)])
        self.assertIn("Материал №1.", self.issue([old], mode="weekly")[0])
        release = dict(old, snippet="Released v3.1 with a fix for data loss")
        self.ask.return_value = json.dumps([dict(article(1), event_date="2026-12-16")])
        self.assertIn("Материал №1.", self.issue([release])[0])
        self.assertEqual(self.ask.call_count, 2)

    def test_retains_ambiguous_dates_new_evidence_and_unfamiliar_sources(self):
        reason = self.auto.screen_reason
        for stamp in (None, "", "invalid", "2020-04-04", "2020-04-04T00:00:00", START.isoformat(),
                      START.astimezone(timezone(timedelta(hours=5))).isoformat(),
                      (NOW + timedelta(days=1)).isoformat()):
            with self.subTest(stamp=stamp):
                self.assertIsNone(reason(candidate(published_at=stamp), START))
        paper = candidate(source_id="hf_papers", source_type="research",
                          discovered_via=[dict(source="Hugging Face · Daily Papers", date=NOW.isoformat())])
        self.assertEqual(reason(paper, START), "old_discovery")
        for item in (dict(paper, title="Revised version and new code released"),
                     dict(paper, snippet="Authors withdrew this paper yesterday"),
                     dict(paper, snippet="Code published today"),
                     dict(paper, discovered_via=paper["discovered_via"] + [dict(source="another")]),
                     candidate(source_type="official_feed"), candidate(source_type="github_trending"),
                     candidate(source_type="other"), candidate(snippet="Исправлена потеря данных"),
                     candidate(snippet="Security regression in the new release")):
            self.assertIsNone(reason(item, START), item)

    def test_paper_without_timezone_is_not_silently_dated_by_collector(self):
        for stamp in ("2026-01-03", "2026-01-03T08:00:00", "invalid", None):
            paper = dict(id="2612.11111", title="Paper", summary="Abstract",
                         publishedAt=stamp, submittedOnDailyAt=NOW.isoformat())
            with self.subTest(stamp=stamp), patch.object(self.fetch, "http_get",
                    return_value=json.dumps([dict(paper=paper)]).encode()):
                item, = self.fetch.fetch_hugging_face("https://example.org", False, START, NOW)
                self.assertIsNone(item["published_at"])
                self.assertIsNone(self.auto.screen_reason(item, START))

    def test_social_reaction_cannot_hide_event_test_or_negative_result(self):
        reason = self.auto.screen_reason
        self.assertEqual(reason(social("Teaser and livestream. Stay tuned for more."), START), "commentary")
        self.assertEqual(reason(social("Reactions: Wow!"), START), "commentary")
        self.assertIsNone(reason(dict(social("Wow!"), title="A backup tool deletes files"), START))
        for text in ("", "Teaser and livestream. New version now available.",
                     "Teaser: OCR silently drops invoice lines", "Reactions: Wow! It loses data",
                     "Tune in: backup tool silently deletes files.",
                     "Best announcement ever? The test showed worse results.",
                     "Reactions: integration failed to reconcile invoices.",
                     "Press framing. The price doubled overnight.",
                     "Критики обсуждают сбой распознавания накладных",
                     "Yangi imkoniyat chiqdi", "New research on browser agents"):
            self.assertIsNone(reason(social(text), START), text)

    def test_skipped_items_do_not_displace_retries_or_resurrect_duplicates(self):
        self.ask.side_effect = None
        self.ask.return_value = json.dumps([dict(id=2, skip="unavailable", reason="Тайм-аут")])
        second = candidate(2, published_at=NOW.isoformat())
        held = {}
        self.assertEqual(self.issue([candidate(), second], deferred=held), ("", []))
        self.assertEqual(held["items"][0]["item"]["id"], 2)
        self.assertEqual(held["items"][0]["urls"], [second["normalized_url"]])
        self.ask.return_value = json.dumps([dict(id=2, duplicate_of=1)])
        with self.assertRaisesRegex(ValueError, "duplicate target"):
            self.issue([candidate(), second])

    def test_manual_fetch_exposes_forecast_without_hiding_raw_items(self):
        config = self.root / "sources.json"
        config.write_text(json.dumps({"rss_feeds": [{"id": "test"}]}))
        rows = [candidate(i, published_at="2020-01-01T01:02:03Z", score=3) for i in range(1, 18)]
        with patch.object(sys, "argv", ["fetch", "--dry-run", "--sources", str(config),
                                       "--state-dir", str(self.root)]), \
                patch.object(self.fetch, "parse_feed", return_value=rows), \
                patch("sys.stdout") as output:
            self.assertEqual(self.fetch.main(), 0)
        report = json.loads("".join(c.args[0] for c in output.write.call_args_list))
        self.assertEqual((report["new_count"], len(report["items"])), (17, 17))
        self.assertEqual(report["analysis_count"], 0)
        self.assertEqual(report["analysis_batches"], 0)
        self.assertEqual(report["screened_out"], {"old_discovery": 17})
        self.assertFalse((self.root / "seen.json").exists())

    def test_explicit_manual_fetch_still_remembers_all_returned_candidates(self):
        config = self.root / "sources.json"
        config.write_text(json.dumps({"rss_feeds": [{"id": "test"}]}))
        old = candidate(published_at="2020-01-01T01:02:03Z")
        released = dict(candidate(2), snippet="New release available")
        with patch.object(sys, "argv", ["fetch", "--sources", str(config), "--state-dir", str(self.root)]), \
                patch.object(self.fetch, "parse_feed", return_value=[old, released]), patch("sys.stdout"):
            self.assertEqual(self.fetch.main(), 0)
        history = self.fetch.load_seen(self.root / "seen.json")
        self.assertEqual(set(history["daily"]), {old["normalized_url"], released["normalized_url"]})
