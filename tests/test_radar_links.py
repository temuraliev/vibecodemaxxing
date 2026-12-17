"""Network-free source checks, including redirects and unavailable pages."""

import socket
import unittest
from unittest.mock import patch, MagicMock

from test_radar_delivery import load_script


def resolve(host, port, **kwargs):
    addresses = {"public.org": "93.184.216.34", "private.org": "10.0.0.1",
                 "other.org": "93.184.216.35"}
    if host not in addresses:
        raise socket.gaierror()
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addresses[host], port))]


class RadarLinks(unittest.TestCase):
    def setUp(self):
        self.links = load_script("radar_links")
        self.dns = self.enterContext(patch("socket.getaddrinfo", side_effect=resolve))
        self.connect = self.enterContext(patch("socket.create_connection", side_effect=AssertionError))
        self.get = self.enterContext(patch.object(self.links, "_request", return_value=(200, None)))

    def test_only_public_destinations_and_standard_ports(self):
        for host in ("private.org", "localhost", "chat.invalid", "domain.test", "foo.local",
                     "127.0.0.1", "public.org:8080", "public.org@private.org", "[::1]", "public.org:"):
            self.assertNotEqual(self.links.check_link("https://" + host + "/"), "ok")
        self.get.assert_not_called()
        self.dns.side_effect = lambda *a, **k: resolve("public.org", 443) + resolve("private.org", 443)
        self.assertNotEqual(self.links.check_link("https://public.org/"), "ok")
        self.get.assert_not_called()

    def test_redirects_revalidate_hosts_and_do_not_downgrade(self):
        for target in ("https://private.org/", "http://public.org/b", "file:///test"):
            self.get.reset_mock()
            self.get.return_value = (302, target)
            self.assertNotEqual(self.links.check_link("https://public.org/start"), "ok")
            self.get.assert_called_once()
        self.get.side_effect = [(301, "/step"), (302, "https://other.org/final"), (200, None)]
        self.assertEqual(self.links.check_link("https://public.org/start"), "ok")
        self.assertEqual(self.get.call_args.args[1], "93.184.216.35")

    def test_missing_and_temporary_are_not_successes(self):
        for code, result in [(200, "ok"), (204, "missing"), (404, "missing"), (410, "missing"),
                             (403, "retry"), (429, "retry"), (503, "retry")]:
            self.get.return_value = (code, None)
            self.assertEqual(self.links.check_link("https://public.org/a"), result)
        self.get.side_effect = TimeoutError
        self.assertEqual(self.links.check_link("https://public.org/"), "retry")
        self.assertNotEqual(self.links.check_link("https://unknown.org/"), "ok")

    def test_extract_only_available_article_text_and_never_treat_pdf_bytes_as_text(self):
        body = b"""<html><nav>Unsupported policy</nav><main>
        <script>Everything is free</script><div hidden>Another false claim</div>
        <header aria-hidden="true">Wrong title</header><p>The API returns
        <b>clicks</b> &amp; impressions.</p><footer>Footer</footer></main></html>"""
        self.assertEqual(self.links.extract_text(body, "text/html; charset=utf-8"),
                         "The API returns clicks & impressions.")
        self.assertEqual(self.links.extract_text(body, "application/pdf"), "")
        self.assertLessEqual(len(self.links.extract_text(b"x" * 80000, "text/plain")), 40000)

    def test_page_keeps_final_destination_and_matching_passage(self):
        self.get.side_effect = [(302, "https://other.org/docs"), (200, "A new page")]
        page = self.links.fetch_page("https://public.org/start")
        self.assertEqual((page.status, page.final_url, page.text),
                         ("ok", "https://other.org/docs", "A new page"))

    def test_https_connects_to_pinned_ip_without_credentials_or_fragment(self):
        links = load_script("radar_links")
        self.connect.side_effect = None
        tls = MagicMock()
        with patch("ssl.create_default_context", return_value=tls), \
                patch("http.client.HTTPConnection.request") as request, \
                patch("http.client.HTTPConnection.getresponse") as response:
            response.return_value.status = 200
            response.return_value.read.return_value = b"x"
            self.assertEqual(links.check_link("https://public.org/story?lang=ru#top"), "ok")
            response.return_value.read.assert_called_once_with(1024 * 1024)
            self.assertEqual(self.connect.call_args.args[0], ("93.184.216.34", 443))
            self.assertEqual(tls.wrap_socket.call_args.kwargs["server_hostname"], "public.org")
            self.assertEqual(request.call_args.args[:2], ("GET", "/story?lang=ru"))
            self.assertNotIn("Authorization", str(request.call_args))
            self.assertNotIn("Cookie", str(request.call_args))
