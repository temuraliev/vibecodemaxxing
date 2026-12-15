"""Explicit local Chrome integration. Run separately from Stop, using synthetic data."""

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from test_collected import CollectionFixture
from collected import browser_timeout

PAGE = """<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
<button id="add" onclick="document.querySelector('#sum').textContent='90 ₽'">Add</button>
<output id="sum">0</output>"""


class BrowserCollection(CollectionFixture):
    def setUp(self):
        super().setUp()
        self.command_timeout = browser_timeout() + 15
        for key in ("VIBECODE_PLAYWRIGHT_CORE", "VIBECODE_CHROME", "VIBECODE_BROWSER_TIMEOUT"):
            if key in os.environ:
                self.env[key] = os.environ[key]
        self.script(self.root / "scripts/verify.sh", "exit 0")
        self.base = self.commit()
        self.page = self.src / "cart.html"
        self.page.write_text(PAGE)
        self.head = self.commit()
        self.step = dict(page="src/cart.html", screen="cart", action="add", click="#add",
                         result="#sum", expected="90 ₽")
        self.plan = dict(tests={}, ui=[self.step])

    def test_mobile_and_desktop_and_owner_and_screenshot_recheck(self):
        info = self.collect()
        manifest = Path(info["manifest"])
        ui = json.loads(manifest.read_text())["ui"]
        self.assertEqual([(s["device"], s["before"], s["observed"]) for s in ui],
                         [("mobile", "0", "90 ₽"), ("desktop", "0", "90 ₽")])
        decision = self.publish(info)["reviews"][-1]
        self.assertEqual(len(decision["ui"]), 2)
        self.gates(code=2)
        self.gates(owner=True)
        (manifest.parent / ui[0]["shot"]).write_bytes((manifest.parent / ui[1]["shot"]).read_bytes())
        self.gates(code=2, owner=True)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_one_collection_covers_both_proof_types_or_neither(self):
        (self.src / "amount.py").write_text("def price(n, d): return n - d")
        test = self.src / "test_amount.py"
        test.write_text("import unittest\nfrom amount import price\nclass Cart(unittest.TestCase):\n"
                        "    def test_sum(self):\n        assert price(100, 10) == 90, 'discount'\n")
        self.base = self.commit()
        test.write_text(test.read_text().replace("100, 10", "120, 30"))
        self.page.write_text(PAGE.replace(">Add<", ">Add item<"))
        self.head = self.commit()
        self.plan["tests"]["src/test_amount.py:4"] = dict(
            target="src/amount.py", replace=["n - d", "n + d"], expect="discount")
        capture = self.collect()
        self.step["click"] = "#sum"
        self.assertIn("observed", self.collect(code=2)["reason"])
        self.publish(capture, code=2)
        self.gates(code=2, owner=True)
        self.step["click"] = "#add"
        good = self.publish(self.collect())["reviews"][-1]
        self.assertEqual((len(good["tests"]), len(good["ui"])), (1, 2))
        self.gates(owner=True)

    def test_disabled_button_already_visible_and_partial_results(self):
        for html, reason in [
            (PAGE.replace("<button ", "<button disabled "), "disabled"),
            (PAGE.replace("onclick=", "data-unused=").replace(">0<", ">90 ₽<"), "already"),
            (PAGE + "<script>if (innerWidth > 900) document.querySelector('button').disabled=true</script>",
             "desktop"),
        ]:
            with self.subTest(case=reason):
                self.page.write_text(html)
                self.head = self.commit()
                self.assertIn(reason, self.collect(code=2)["reason"])
                self.gates(code=2, owner=True)

    def test_unrelated_or_hidden_result_is_not_success(self):
        self.page.write_text(PAGE.replace('id="sum"', 'id="sum" style="opacity:0"'))
        self.head = self.commit()
        self.assertIn("observed", self.collect(code=2)["reason"])
        self.gates(code=2, owner=True)

    def test_transparent_child_or_invisible_button_cannot_pass(self):
        for html in (PAGE.replace("textContent='90 ₽'", "innerHTML='<span style=opacity:0>90 ₽</span>'"),
                     PAGE.replace("<button ", "<button style='opacity:0' ")):
            with self.subTest(page=html):
                self.page.write_text(html)
                self.head = self.commit()
                self.collect(code=2)
                self.gates(code=2, owner=True)

    def test_explicit_live_loopback_origin_and_no_redirects(self):
        requests = []

        class Shop(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/elsewhere")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html;charset=utf-8")
                self.end_headers()
                self.wfile.write(PAGE.encode())

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Shop) as site:
            worker = threading.Thread(target=site.serve_forever)
            worker.start()
            try:
                options = ("--ui-url", f"http://127.0.0.1:{site.server_port}")
                self.step["page"] = "/redirect"
                self.collect(code=2, extra=options)
                self.assertNotIn("/elsewhere", requests)
                self.step["page"] = "/cart"
                self.publish(self.collect(extra=options))
                self.assertEqual(requests.count("/cart"), 2)
                self.gates(owner=True)
            finally:
                site.shutdown()
                worker.join()


if __name__ == "__main__":
    unittest.main()
