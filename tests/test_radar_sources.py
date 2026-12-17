"""Replay public formats locally. Never contact providers or mark real entries seen."""

import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from test_radar_delivery import load_script


UTC = timezone.utc
NOW = datetime(2026, 12, 15, 9, tzinfo=UTC)
DATE = NOW.isoformat()
OLD = (NOW - timedelta(days=30)).isoformat()
PAPER = "2612.11111"
POST = "https://x.com/Example/status/1234567890123456789"


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


def roundup(link, stamp=DATE):
    return f"""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>
    <title>AI roundup</title><link>{link}</link><pubDate>{stamp}</pubDate>
    <description>News</description><content:encoded><![CDATA[
    <p>OCR experiment <a href="{POST}?s=20">original</a>
    <a href="https://twitter.com/Example/status/1234567890123456789">copy</a></p>
    <p><a href="https://www.reddit.com/r/LocalLLaMA/comments/abc123/one/">A test</a></p>
    <a href="https://reddit.com/r/LocalLLaMA/comments/abc123/two/">Same</a>
    <a href="https://x.com.invalid/Example/status/123">Spoof</a>
    <a href="https://x.com/Example">Profile</a>
    ]]></content:encoded></item></channel></rss>""".encode()


def atom(url, title="Paper", stamp=DATE, extra=""):
    return f"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/">
    <entry><title>{title}</title><link rel="alternate" href="{url}"/>
    <updated>{DATE}</updated><published>{stamp}</published>{extra}</entry></feed>""".encode()


class RadarSources(unittest.TestCase):
    def setUp(self):
        self.fetch = load_script("radar-fetch")
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(self.fetch, "datetime", Clock))
        self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("network")))
        self.enterContext(patch("subprocess.run", side_effect=AssertionError("external command")))
        self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.urls = {}
        self.rss = []
        self.cfg = {"rss_feeds": self.rss}

    def feed(self, key, payload, kind="newsletter", **options):
        url = f"https://example.org/{key}"
        self.urls[url] = payload
        self.rss.append(dict(id=key, name=key, category="ai_agents", url=url, kind=kind, **options))

    def respond(self, url, *args, **kwargs):
        if url in self.urls:
            response = self.urls[url]
            if isinstance(response, Exception):
                raise response
            return response
        parsed = urlsplit(url)
        if parsed.hostname == "hn.algolia.com":
            return json.dumps({"hits": [dict(objectID=str(i), url=link, title="Discussion", created_at=DATE)
                                        for i, link in enumerate(self.hn_links)]}).encode()
        if parsed.hostname == "huggingface.co" and parsed.path == "/api/daily_papers":
            day = parse_qs(parsed.query)["date"][0]
            if day != DATE[:10]:
                return b"[]"
            paper = dict(id=PAPER, title="Paper", summary="Evaluation", publishedAt=OLD,
                         submittedOnDailyAt=DATE, upvotes=21)
            return json.dumps([dict(paper=paper)]).encode()
        if parsed.hostname == "huggingface.co" and parsed.path == "/api/models":
            return json.dumps([dict(id=f"org/{name}", createdAt=dt, pipeline_tag="ocr", likes=3)
                               for name, dt in [("new", DATE), ("old", OLD)]]).encode()
        raise AssertionError("Unexpected URL")

    def collect(self, *args):
        path = self.root / "sources.json"
        path.write_text(json.dumps(self.cfg))
        argv = ["fetch", "--sources", str(path), "--state-dir", str(self.root), *args]
        with patch.object(sys, "argv", argv), patch.object(self.fetch, "http_get", side_effect=self.respond), \
                patch("sys.stdout", new_callable=io.StringIO) as stdout:
            stdout.reconfigure = lambda **kwargs: None
            self.assertEqual(self.fetch.main(), 0)
            return json.loads(stdout.getvalue())

    def test_selective_social_coverage_preserves_origin_and_history(self):
        self.feed("first", roundup("https://example.org/1"), social_links=True)
        self.feed("second", roundup("https://example.org/2"), social_links=True)
        self.feed("past", roundup("https://example.org/3", OLD), social_links=True)
        data = self.collect("--dry-run")
        self.assertEqual(data["errors"], [])
        self.assertEqual(data["new_count"], 4)
        self.assertFalse((self.root / "seen.json").exists())
        posts = [x for x in data["items"] if x["source_type"] == "social_reference"]
        self.assertEqual({x["source_id"] for x in posts}, {"x", "reddit"})
        self.assertTrue(any(x["url"] == POST for x in posts))
        for post in posts:
            self.assertIsNone(post["published_at"])
            self.assertEqual({d["url"] for d in post["discovered_via"]},
                             {"https://example.org/1", "https://example.org/2"})
            self.assertTrue(all(d["date"] == DATE for d in post["discovered_via"]))
        self.assertEqual(self.collect("--dry-run", "--max-items", "3")["new_count"], 3)
        self.assertEqual(self.collect()["new_count"], 4)
        self.assertEqual(self.collect()["new_count"], 0)
        self.assertEqual(self.collect("--mode", "weekly", "--dry-run")["new_count"], 4)

    def test_hugging_face_papers_models_and_arxiv(self):
        self.cfg["hugging_face"] = {"enabled": True}
        data = self.collect("--dry-run")
        self.assertEqual(data["errors"], [])
        self.assertEqual(data["new_count"], 2)
        paper = next(x for x in data["items"] if x["source_id"] == "hf_papers")
        self.assertEqual(paper["published_at"], OLD)
        self.assertEqual(paper["discovered_via"][0]["date"], DATE)
        self.assertIn("https://huggingface.co/org/new", {x["url"] for x in data["items"]})
        self.feed("arxiv", atom(f"https://arxiv.org/abs/{PAPER}v2"), "research")
        combined = self.collect("--dry-run")
        self.assertEqual(combined["new_count"], 2)
        record = next(x for x in combined["items"] if PAPER in x["url"])
        self.assertEqual(record["normalized_url"], f"https://arxiv.org/abs/{PAPER}")
        self.assertIn(f"https://huggingface.co/papers/{PAPER}", [d["url"] for d in record["discovered_via"]])
        self.assertFalse((self.root / "seen.json").exists())

    def test_youtube_publication_not_update_and_fault_isolation(self):
        url = "https://www.youtube.com/watch?v=abc"
        self.feed("video", atom(url, "Demo", extra="<media:group><media:description>Transcript? No, description.</media:description></media:group>"), "video")
        self.feed("old", atom(url + "old", stamp=OLD), "video")
        self.feed("broken", b"<html><body>Log in</body></html>")
        self.feed("down", TimeoutError())
        self.feed("disabled", b"no", enabled=False)
        self.feed("future", atom(url + "future", stamp=(NOW + timedelta(days=5)).isoformat()), "video")
        data = self.collect("--dry-run")
        self.assertEqual({e["source"] for e in data["errors"]}, {"broken", "down"})
        self.assertEqual(data["new_count"], 1)
        self.assertEqual(data["items"][0]["source_type"], "video")
        self.assertIn("description", data["items"][0]["snippet"])

    def test_batch_estimate_only_counts_new_unique_items(self):
        for i in range(17):
            self.feed(f"news{i}", atom(f"https://example.org/news/{i}"))
        self.feed("duplicate", atom("https://example.org/news/1"))
        self.assertEqual(self.collect("--dry-run")["analysis_batches"], 2)
        self.assertEqual(self.collect("--dry-run", "--max-items", "16")["analysis_batches"], 1)
        self.assertEqual(self.collect()["new_count"], 17)
        self.assertEqual(self.collect()["analysis_batches"], 0)

    def test_discussion_dates_never_replace_post_or_paper_dates(self):
        self.cfg["hacker_news"] = {"enabled": True}
        self.hn_links = [POST, f"https://huggingface.co/papers/{PAPER}",
                         f"https://arxiv.org/pdf/{PAPER}v2.pdf"]
        standalone = self.collect("--dry-run")
        self.assertEqual(standalone["new_count"], 2)
        self.assertEqual({row["source_type"] for row in standalone["items"]}, {"social_reference", "research"})
        for row in standalone["items"]:
            self.assertIsNone(row["published_at"])
            self.assertEqual(row["discovered_via"][0]["date"], DATE)
        self.cfg["hugging_face"] = {"enabled": True}
        self.feed("first", roundup("https://example.org/1"), social_links=True)
        result = self.collect("--dry-run")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["new_count"], 5)
        papers = [row for row in result["items"] if PAPER in row["url"]]
        self.assertEqual(len(papers), 1)
        self.assertEqual(papers[0]["url"], f"https://arxiv.org/abs/{PAPER}")
        self.assertEqual(papers[0]["published_at"], OLD)
        self.assertEqual(papers[0]["source_type"], "research")
        x = next(row for row in result["items"] if row["url"] == POST)
        self.assertIsNone(x["published_at"])
        self.assertEqual(x["source_type"], "social_reference")
        for row in [papers[0], x]:
            links = {item["url"] for item in row["discovered_via"]}
            self.assertTrue(any("news.ycombinator.com" in link for link in links))
            self.assertGreater(len(links), 1)

    def test_discussion_of_an_ordinary_page_and_updated_feed_are_not_publication_dates(self):
        self.cfg["hacker_news"] = {"enabled": True}
        self.hn_links = ["https://example.org/old"]
        self.feed("changed", atom("https://example.org/changed").replace(
            f"<published>{DATE}</published>".encode(), b""))
        results = self.collect("--dry-run")
        self.assertEqual(len(results["items"]), 2)
        for item in results["items"]:
            self.assertIsNone(item["published_at"])
            self.assertEqual(item["discovered_via"][0]["date"], DATE)
        self.feed("direct", atom(self.hn_links[0], stamp=(NOW - timedelta(hours=5)).isoformat()))
        first = next(i for i in self.collect("--dry-run")["items"] if i["url"] == self.hn_links[0])
        self.assertEqual(first["published_at"], (NOW - timedelta(hours=5)).isoformat())
        self.assertEqual(first["discovered_via"][0]["date"], DATE)

    def test_legacy_history_is_recognized_without_rewriting_it(self):
        old = {POST: DATE, f"https://arxiv.org/abs/{PAPER}v2": DATE,
               "https://reddit.com/r/LocalLLaMA/comments/abc123/old-title": DATE}
        path = self.root / "seen.json"
        path.write_text(json.dumps({"daily": old, "weekly": {}}))
        before = path.read_bytes()
        self.feed("first", roundup("https://example.org/1"), social_links=True)
        self.feed("paper", atom(f"https://arxiv.org/pdf/{PAPER}v1"), "research")
        self.assertEqual(self.collect("--dry-run")["new_count"], 1)
        self.assertEqual(self.collect("--mode", "weekly", "--dry-run")["new_count"], 4)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.collect()["new_count"], 1)
        self.assertTrue(old.keys() <= json.loads(path.read_text())["daily"].keys())

    def test_broken_metadata_is_visible_and_cannot_erase_the_rest(self):
        self.cfg["hugging_face"] = {"enabled": True}
        self.urls["https://huggingface.co/api/daily_papers?date=2026-12-15&limit=100"] = b'{"detail":"busy"}'
        self.feed("broken_date", atom("https://example.org/1", stamp="no date"))
        self.feed("bad_link", atom("https://[broken"))
        self.feed("news", atom("https://example.org/2"))
        data = self.collect("--dry-run")
        self.assertEqual({e["source"] for e in data["errors"]}, {"broken_date", "bad_link", "hf_papers_2026-12-15"})
        self.assertEqual({x["source_id"] for x in data["items"]}, {"news", "hf_models"})

    def test_source_inventory_and_editor_instructions(self):
        reader = load_script("radar-ui")
        config = reader.load_sources_normalized()
        self.assertEqual(reader.validate_sources_payload(config), (True, ""))
        feeds = [f for f in config["rss_feeds"] if f["enabled"]]
        self.assertTrue({"video", "newsletter", "blog", "research"} <= {f.get("kind") for f in feeds})
        self.assertTrue({"yandex_webmaster", "n8n_blog", "codrops", "ahrefs", "arxiv_agents", "metr"}
                        <= {f["id"] for f in feeds})
        self.assertTrue(any(f.get("social_links") for f in feeds))
        self.assertTrue(config["hugging_face"]["enabled"])
        prompt = load_script("radar_editor").digest_prompt("daily", DATE, "test.json")
        for marker in ("discovered_via", "первоисточник", "препринт", "YouTube", "дату оригинала"):
            self.assertIn(marker, prompt)
