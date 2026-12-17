"""Dated events on old project cards must reach source verification."""

from datetime import timedelta
import unittest
from unittest.mock import patch

from test_radar_delivery import load_script
from test_radar_screen import NOW, candidate


class RadarReleaseDate(unittest.TestCase):
    def test_dated_release_reaches_analyst(self):
        auto = load_script("radar-auto")
        release = candidate(2, title="example/ocr (42★, Python)",
                            snippet="2026-12-16: OCR 2.0 is out for Windows.")
        data = dict(generated_at=NOW.isoformat(), items=[candidate(1), release], errors=[])
        with patch.object(auto, "collect", return_value=data), \
                patch.object(auto, "analyze_batch", return_value={}) as analyze:
            text, urls = auto.make_digest("daily", "fake", NOW.date().isoformat())
        assert analyze.call_count == 1, "dated-release-not-analyzed"
        self.assertEqual(analyze.call_args.args[3], [dict(release, id=2)])
        self.assertEqual(urls, [release["normalized_url"]])
        self.assertEqual(text, "")

        # A date alone is a reason to check a source only for the relevant issue.
        old = candidate(published_at=(NOW - timedelta(days=30)).isoformat())
        daily = NOW - timedelta(hours=36)
        weekly = NOW - timedelta(days=7)
        recent = dict(old, snippet="2026-12-13: OCR for Windows")
        self.assertIsNone(auto.screen_reason(recent, weekly))
        self.assertEqual(auto.screen_reason(recent, daily), "old_discovery")
        self.assertIsNone(auto.screen_reason(dict(old, title="OCR 2.0 is out for Windows"), daily))
        self.assertIsNone(auto.screen_reason(dict(old, title="OCR version 2.0"), daily))
        self.assertIsNone(auto.screen_reason(dict(old, title="OCR 2026-12-14"), daily))
        self.assertEqual(auto.screen_reason(dict(old, title="OCR 2026-12-13"), daily), "old_discovery")
        self.assertEqual(auto.screen_reason(dict(old, title="OCR 98.2%"), daily), "old_discovery")
