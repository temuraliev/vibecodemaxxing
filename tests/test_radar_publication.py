"""A fresh mention does not change the date of the underlying material."""

from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


class RadarPublication(unittest.TestCase):
    def test_trending_discovery_is_not_a_release(self):
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        spec = importlib.util.spec_from_file_location("radar_fetch", scripts / "radar-fetch.py")
        fetch = importlib.util.module_from_spec(spec)
        with patch.object(sys, "path", [str(scripts), *sys.path]):
            spec.loader.exec_module(fetch)
        page = b'<article class="Box-row"><h2><a href="/org/old">old</a></h2></article>'
        now = datetime(2026, 12, 15, 9, tzinfo=timezone.utc)
        with patch.object(fetch, "http_get", return_value=page):
            story, = fetch.fetch_github_trending_page({"name": "popular"}, "weekly", now)
        self.assertEqual(story["url"], "https://github.com/org/old")
        assert story["published_at"] is None, "radar-discovery-is-not-publication"
        self.assertEqual(story["discovered_via"][0]["date"], now.isoformat())
