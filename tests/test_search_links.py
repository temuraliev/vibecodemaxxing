"""Follow the same links in opposite directions, using synthetic offline snapshots."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/vibecode-harness"
AUDIT = PLUGIN / "tools/search_audit.py"
ASSETS = PLUGIN / "skills/search-specialist/assets"
BOOKS = "https://example.org/books"
GUIDE = "https://guide.test/list"


class LinkAudit(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.site = json.loads((ASSETS / "site.json").read_text())
        self.page = self.site["pages"][0]

    def run_report(self, option="site", *, code=0, check=False):
        data = getattr(self, option)
        raw = json.dumps(data)
        source = self.folder / "input.json"
        source.write_text(raw)
        command = [sys.executable, "-IB", str(AUDIT), str(ASSETS / "location.json"), "--" + option, str(source)]
        if check:
            command.append("--check")
        proc = subprocess.run(command, cwd=self.folder, capture_output=True, text=True, timeout=8)
        self.assertEqual(proc.returncode, code, proc.stderr)
        self.assertEqual(list(self.folder.iterdir()), [source])
        self.assertEqual(source.read_text(), raw)
        if code == 2:
            self.assertNotIn("Traceback", proc.stderr)
            self.assertFalse(proc.stdout)
            return
        report = json.loads(proc.stdout)
        self.assertEqual(report["business"], "unmeasured")
        self.assertEqual(report["visibility"], "unmeasured")
        if check:
            self.assertEqual(report["checks"], {option: report[option]["status"]})
        return report[option]

    def test_heading_hierarchy_and_real_text(self):
        self.page["html"] = self.page["html"].replace(
            "</head>", '<meta name="Description" content="Opening hours"></head>').replace(
                "</body>", '<h2>  Open <span>today</span>  </h2><h4>Floor</h4><h5>Desk</h5><h6>Seat</h6>'
                '<h2>  </h2><h3>Меню</h3><h3>Меню</h3><template><h1>Fake</h1></template>'
                '<script>"<h1>Wrong</h1>"</script><img src="logo"><img alt=""><img alt="Shop"></body>')
        page = self.run_report(check=True)["pages"][0]
        self.assertIn("on_page", page)
        item = page["on_page"]
        self.assertEqual(item["descriptions"], ["Opening hours"])
        self.assertEqual([h["level"] for h in item["headings"]], [1, 2, 4, 5, 6, 2, 3, 3])
        self.assertEqual(item["headings"][1]["text"], "Open today")
        self.assertCountEqual([issue["code"] for issue in item["review"]],
                              ["heading-skip", "empty-heading", "repeated-heading", "missing-alt"])
        self.assertEqual(item["images"], {"count": 3, "missing_alt": 1, "empty_alt": 1})

    def test_internal_graph_duplicates_and_external_direction(self):
        self.page["html"] = self.page["html"].replace("</body>",
            '<a href="order#time"><b>Запись</b> на сегодня</a><a href="/order">Другая запись</a>'
            '<a rel="NOFOLLOW" href="https://guide.test/list">Гид</a><a href="#section">Содержание</a>'
            '<a href="mailto:test@example.org">Mail</a><a href="/faq"></a></body>')
        self.site["pages"].append(dict(self.page, url="https://example.org/order",
                                      html=self.page["html"].replace("/books", "/order")))
        self.site["expected"].append(dict(group="order", lang="en", url="https://example.org/order"))
        a, b = [p["on_page"] for p in self.run_report(check=True)["pages"]]
        self.assertEqual(len(a["links"]), 4)
        self.assertEqual(a["links"][0]["anchor"], "Запись на сегодня")
        self.assertEqual(a["links"][0]["status"], 200)
        self.assertFalse(a["links"][2]["internal"])
        self.assertEqual(a["links"][2]["rel"], ["nofollow"])
        self.assertIsNone(a["links"][3]["status"])
        self.assertEqual(b["incoming_from"], [BOOKS])
        self.assertEqual(a["incoming_from"], [])
        self.assertTrue({"duplicate-title", "duplicate-h1", "empty-anchor"}.issubset(
            {issue["code"] for issue in a["review"]}))
        self.site["pages"][1].update(status=404, html=None)
        a, b = self.run_report(check=True, code=1)["pages"]
        self.assertEqual(a["on_page"]["links"][0]["status"], 404)
        self.assertIsNone(b["on_page"])

    def test_error_page_does_not_count_as_an_incoming_page(self):
        broken = "https://example.org/old"
        self.site["expected"].append(dict(url=broken, group="old", lang="en"))
        self.site["pages"].append(dict(self.page, url=broken, status=404,
                                       html='<a href="/books">Go back</a>'))
        item = self.run_report(check=True, code=1)["pages"][0]["on_page"]
        self.assertEqual(item["incoming_from"], [])

    def fixture(self):
        self.source = dict(url=GUIDE, status=200, reported=[BOOKS],
                           html=f'<a href="{BOOKS}">Example Books</a>')
        self.backlinks = dict(location="example-books", date="2026-09-10", hosts=["example.org"],
                              targets={BOOKS: 200}, sources=[self.source])

    def links(self, code=0):
        return self.run_report("backlinks", check=True, code=code)

    def test_incoming_links_by_pair_not_by_placement(self):
        self.fixture()
        self.source["html"] += (f'<a href="{BOOKS}#menu" rel="SPONSORED nofollow"><img alt="Каталог"></a>'
                                '<a href="https://example.org.evil.test/books">Wrong</a>'
                                '<a href="https://notexample.org/books">Wrong</a>'
                                '<a href="/news">Internal to source</a>'
                                '<script>"<a href=https://example.org/test>"</script>')
        self.source["reported"].append(BOOKS + "#reviews")
        self.backlinks["sources"].append(dict(self.source, url=GUIDE + "/second",
                                              html='<a href="//EXAMPLE.ORG:443/books">Заказать</a>'))
        report = self.links()
        self.assertEqual((report["observed_pairs"], report["referring_hosts"]), (2, 1))
        self.assertEqual(len(report["pairs"]), 2)
        pair = next(x for x in report["pairs"] if x["source"] == GUIDE)
        self.assertEqual(pair["target"], BOOKS)
        self.assertEqual(pair["placements"][1], {"anchor": "Каталог", "rel": ["nofollow", "sponsored"]})
        self.assertEqual(len(pair["placements"]), 2)

    def test_only_observed_broken_targets_are_blocked(self):
        self.fixture()
        self.backlinks["targets"][BOOKS] = 404
        report = self.links(1)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["pairs"][0]["target_status"], 404)
        for status, html, presence in [(200, "Example Books", "not_in_snapshot"),
                                       (404, self.source["html"], "source_unavailable"),
                                       (200, None, "unverified"), (None, None, "unverified")]:
            self.source.update(status=status, html=html)
            report = self.links(1)
            self.assertNotEqual(report["status"], "blocked")
            self.assertEqual(report["observed_pairs"], 0)
            self.assertEqual(report["pairs"][0]["presence"], presence)

    def test_unknowns_redirects_and_new_discoveries(self):
        self.fixture()
        self.source.update(reported=[], html='<base href="https://shop.example.org/">'
                           '<a href="/sale?lang=uz"><span>Chegirma</span></a>')
        target = "https://shop.example.org/sale?lang=uz"
        self.assertEqual(self.links(1)["status"], "incomplete")
        for code, expected in ((None, "incomplete"), (301, "review"), (403, "review"),
                               (410, "blocked"), (503, "review"), (200, "clear")):
            self.backlinks["targets"] = {target: code}
            details = self.links(0 if code == 200 else 1)
            self.assertEqual((details["status"], details["observed_pairs"]), (expected, 1))
            self.assertFalse(details["pairs"][0]["reported"])
        self.backlinks["sources"] = []
        self.assertEqual(self.links(1)["status"], "incomplete")

    def test_no_self_link_and_no_cross_project_inputs(self):
        for key, value in (("url", BOOKS), ("url", "https://www.example.org/x"), ("url", "https://./"),
                           ("url", "https://example.org./post"), ("url", "https://user:pass@guide.test/"),
                           ("reported", [GUIDE]), ("reported", ["file:///sample"]), ("status", True)):
            self.fixture()
            self.source[key] = value
            self.links(2)
        for key, value in (("location", "other"), ("date", "2026-11-31"), ("hosts", ["org"]),
                           ("hosts", ["example.org/x"]), ("targets", {GUIDE: 200}), ("targets", {BOOKS: "200"})):
            self.fixture()
            self.backlinks[key] = value
            self.links(2)
        self.fixture()
        self.backlinks["sources"].append(dict(self.source, url=GUIDE + "#part"))
        self.links(2)

    def test_packaged_reference_example(self):
        asset = PLUGIN / "skills/backlink-audit/assets/links.json"
        self.backlinks = json.loads(asset.read_text())
        result = self.links(1)
        self.assertEqual((result["status"], result["observed_pairs"]), ("blocked", 1))
