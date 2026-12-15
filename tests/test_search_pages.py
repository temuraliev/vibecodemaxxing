"""Act as a project with two public translations and a fixed set of release targets."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/vibecode-harness"
AUDIT = PLUGIN / "tools/search_audit.py"
ASSETS = PLUGIN / "skills/search-specialist/assets"
URL = "https://example.org/"


def page(lang):
    links = "".join(f'<link rel="alternate" hreflang="{code}" href="{URL}{code}">'
                    for code in ("ru", "uz"))
    body = (f'<html lang="{lang}"><head><title>Books {lang}</title>'
            f'<link rel="canonical" href="/{lang}">{links}</head>'
            '<body><h1>Books</h1></body></html>')
    return dict(url=URL + lang, status=200, html=body,
                x_robots_tag=[], crawl={"googlebot": "allowed", "yandex": "allowed",
                                        "oai-searchbot": "allowed"})


class Website(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.site = dict(location="example-books", date="2026-09-10",
                         expected=[dict(group="shop", lang=code, url=URL + code) for code in ("ru", "uz")],
                         targets=["googlebot", "yandex", "oai-searchbot"], pages=[page("ru"), page("uz")])

    def audit(self, *args, code=0):
        manifest = self.folder / "site.json"
        manifest.write_text(json.dumps(self.site))
        before = manifest.read_bytes()
        cmd = [sys.executable, "-IB", str(AUDIT), str(ASSETS / "location.json"), "--site", str(manifest), *args]
        run = subprocess.run(cmd, cwd=self.folder, capture_output=True, text=True, timeout=8)
        self.assertEqual(run.returncode, code, run.stderr)
        self.assertEqual(before, manifest.read_bytes())
        self.assertEqual(list(self.folder.iterdir()), [manifest])
        if code == 2:
            self.assertEqual(run.stdout, "")
            self.assertNotIn("Traceback", run.stderr)
            return
        result = json.loads(run.stdout)
        self.assertEqual(result["business"], "unmeasured")
        self.assertEqual(result["visibility"], "unmeasured")
        return result["site"]

    def test_existing_pages_and_misleading_markup(self):
        site = self.audit("--check")
        self.assertEqual(site["status"], "clear")
        self.assertEqual([p["issues"] for p in site["pages"]], [[], []])
        item = self.site["pages"][0]
        block = '<meta name="robots" content="noindex">'
        extra = (f'<!--{block}--><script>prompt="{block}"</script><template>{block}</template>'
                 '<meta name="description" content="googlebot: noindex">'
                 '<meta name="googlebot-news" content="none"><meta name="robots" content="noimageindex">')
        item["html"] = item["html"].replace("</head>", extra + "</head>")
        item["x_robots_tag"] = ["otherbot: noindex, nofollow", "GoogleBot: noimageindex"]
        self.assertEqual(self.audit("--check")["status"], "clear")

    def test_http_and_html_robots_are_independent(self):
        ru, uz = self.site["pages"]
        ru["x_robots_tag"] = ["noarchive", "GoogleBot: nofollow, NOINDEX"]
        uz["html"] = uz["html"].replace("</head>", '<meta name="YaNdEx" content="none"></head>')
        report = self.audit()
        self.assertEqual(report["status"], "blocked")
        errors = [p["issues"] for p in report["pages"]]
        self.assertEqual([(group[0]["code"], group[0]["target"]) for group in errors],
                         [("header-noindex", "googlebot"), ("meta-noindex", "yandex")])
        self.assertEqual(self.audit("--check", code=1), report)
        ru["x_robots_tag"] = ["none"]
        self.assertEqual({i["target"] for i in self.audit()["pages"][0]["issues"]}, {"yandex", "googlebot"})

    def test_all_translation_edges_and_canonical(self):
        for pos, lang in ((0, "uz"), (1, "ru"), (0, "ru"), (1, "uz")):
            item = self.site["pages"][pos]
            original = item["html"]
            item["html"] = original.replace(f'hreflang="{lang}"', 'hreflang="x-default"')
            issue = self.audit("--check", code=1)["pages"][pos]["issues"][0]
            self.assertEqual((issue["code"], issue["expected"]), ("alternate", URL + lang))
            item["html"] = original
        uz = self.site["pages"][1]
        uz["html"] = uz["html"].replace('href="/uz"', 'href="/ru"')
        problem = self.audit("--check", code=1)["pages"][1]["issues"][0]
        self.assertEqual((problem["code"], problem["found"]), ("canonical", [URL + "ru"]))
        uz["html"] = page("uz")["html"].replace("<head>", '<head><base href="https://other.example/">')
        self.assertEqual(self.audit()["status"], "blocked")

    def test_unavailable_page_missing_evidence_and_deliberate_crawl_policy(self):
        ru, uz = self.site["pages"]
        ru.update(status=503, html=None)
        uz["crawl"]["oai-searchbot"] = "blocked"
        report = self.audit("--check", code=1)
        self.assertIn("http", [i["code"] for i in report["pages"][0]["issues"]])
        self.assertEqual(report["pages"][1]["issues"][0]["target"], "oai-searchbot")
        self.site["targets"].remove("oai-searchbot")
        for item in self.site["pages"]:
            del item["crawl"]["oai-searchbot"]
        self.site["pages"].remove(ru)
        missing = self.audit("--check", code=1)
        self.assertEqual(missing["status"], "incomplete")
        self.assertEqual(missing["pages"][0]["issues"][0]["code"], "missing")
        self.site["expected"].pop(0)
        self.assertEqual(self.audit("--check")["status"], "clear")
        for key in ("status", "x_robots_tag", "html"):
            value, uz[key] = uz[key], None
            self.assertEqual(self.audit("--check", code=1)["status"], "incomplete", key)
            uz[key] = value
        uz["crawl"]["googlebot"] = "unknown"
        self.assertEqual(self.audit("--check", code=1)["status"], "incomplete")

    def test_untrusted_or_ambiguous_snapshot(self):
        self.site["location"] = "cafe"
        self.audit(code=2)
        self.site["location"] = "example-books"
        ru = self.site["pages"][0]
        for key, value in (("url", "file:///etc/hosts"), ("url", URL + "uz"), ("status", True),
                           ("crawl", {}), ("x_robots_tag", "ignored"), ("url", URL + "unplanned")):
            prior, ru[key] = ru[key], value
            self.audit(code=2)
            ru[key] = prior
        self.site["expected"][0]["lang"] = "UZ"
        self.audit(code=2)
        self.site["expected"][0]["lang"] = "ru"
        ru.update(html="some text from the search results")
        self.assertNotEqual(self.audit("--check", code=1)["status"], "clear")

    def test_packaged_example_and_warnings(self):
        self.site = json.loads((ASSETS / "site.json").read_text())
        self.assertEqual(self.audit("--check")["status"], "clear")
        self.site["pages"][0]["html"] = "<html><head></head><body></body></html>"
        result = self.audit()
        self.assertTrue({"title", "heading", "canonical"}.issubset(
            {issue["code"] for issue in result["pages"][0]["issues"]}))
