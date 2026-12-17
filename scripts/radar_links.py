"""Check public evidence pages without caller credentials, implicit redirects or proxy settings."""

from html.parser import HTMLParser
from http.client import HTTPConnection, HTTPException
from ipaddress import ip_address
import re
import socket
import ssl
from typing import NamedTuple
from urllib.parse import quote, urljoin, urlsplit


class Page(NamedTuple):
    status: str
    text: str = ""
    final_url: str = ""


class VisibleText(HTMLParser):
    """Keep contiguous visible passages, preferring the article over menus and footers."""

    OMIT = {"script", "style", "template", "noscript", "svg", "nav", "footer", "head"}
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
            "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__()
        self.stack = []
        self.parts = []
        self.main = []

    def handle_starttag(self, tag, attrs):
        if tag in self.VOID:
            return
        props = dict(attrs)
        hide = tag in self.OMIT or "hidden" in props or props.get("aria-hidden") == "true"
        inside = tag in {"main", "article"} or props.get("role") == "main"
        if self.stack:
            hide |= self.stack[-1][1]
            inside |= self.stack[-1][2]
        self.stack.append((tag, hide, inside))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if not self.stack or not self.stack[-1][1]:
            self.parts.append(data)
            if self.stack and self.stack[-1][2]:
                self.main.append(data)


def extract_text(data, content_type):
    mime = (content_type or "").split(";")[0].strip().lower()
    if mime not in {"text/html", "application/xhtml+xml", "text/plain", "application/json", ""}:
        return ""
    text = data.decode("utf-8", "replace")
    if mime not in ("text/plain", "application/json"):
        parser = VisibleText()
        try:
            parser.feed(text)
            parser.close()
        except (ValueError, AssertionError):
            return ""
        text = " ".join(parser.main or parser.parts)
    return " ".join(text.split())[:40000]


def _public(address):
    ip = ip_address(address)
    if ip.version == 6:
        if ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip.is_site_local:
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local)


def _request(parts, address):
    """Connect to the checked address, keeping the original hostname for Host and TLS."""
    secure = parts.scheme == "https"
    host = parts.hostname.encode("idna").decode("ascii")
    port = 443 if secure else 80
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if parts.query:
        path += "?" + quote(parts.query, safe="/%?:@!$&'()*+,;=-._~")
    conn = HTTPConnection(host, port, timeout=5)
    try:
        conn.sock = socket.create_connection((address, port), timeout=5)
        if secure:
            conn.sock = ssl.create_default_context().wrap_socket(conn.sock, server_hostname=host)
        conn.request("GET", path, headers={"Host": host, "User-Agent": "VibecodeRadar/1.0",
                                          "Connection": "close", "Accept-Encoding": "identity"})
        response = conn.getresponse()
        try:
            if response.status == 200:
                data = response.read(1024 * 1024)
                if not data:
                    return 204, None
                return 200, extract_text(data, response.getheader("Content-Type"))
            return response.status, response.getheader("Location")
        finally:
            response.close()
    finally:
        conn.close()


def fetch_page(url):
    """Resolve and pin each hop. A reachable page may still have no usable evidence."""
    try:
        for _ in range(4):
            if len(url) > 2048 or any(ord(c) < 33 or c in '\\<>"' for c in url):
                return Page("missing")
            parts = urlsplit(url)
            port = {"https": 443, "http": 80}.get(parts.scheme)
            if (not port or parts.port not in (None, port) or not parts.hostname
                    or parts.username is not None or parts.netloc.endswith(":")):
                return Page("missing")
            host = parts.hostname.encode("idna").decode("ascii").rstrip(".")
            if ("." not in host or not re.fullmatch(r"[a-z0-9.-]+", host)
                    or host.endswith((".invalid", ".test", ".local", ".localhost", ".internal", ".example"))):
                return Page("missing")
            addresses = [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
            if not addresses or not all(_public(address) for address in addresses):
                return Page("missing")
            status, target = _request(parts, addresses[0])
            if status == 200:
                return Page("ok", target or "", url)
            if status not in (301, 302, 303, 307, 308) or not target:
                return Page("missing" if status in (204, 400, 404, 410) else "retry")
            url = urljoin(url, target)
            if parts.scheme == "https" and urlsplit(url).scheme != "https":
                return Page("missing")
    except (ValueError, UnicodeError):
        return Page("missing")
    except (OSError, HTTPException):
        return Page("retry")
    return Page("missing")


def check_link(url):
    return fetch_page(url).status
