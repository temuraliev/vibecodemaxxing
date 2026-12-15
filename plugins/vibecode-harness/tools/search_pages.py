"""Inspect supplied HTML for intended, independently indexable, final URLs. No I/O."""

import re
from collections import defaultdict
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlsplit

ENGINES = {"googlebot", "yandex", "oai-searchbot"}


def http_url(value):
    if not isinstance(value, str) or re.search(r"[\s\\#]", value):
        return False
    url = urlsplit(value)
    return (url.scheme in ("https", "http") and url.hostname and url.hostname.rstrip(".") and url.username is None
            and url.port != 0)


class Markup(HTMLParser):
    """Observe static markup only. Text inside executable elements is not page content."""

    def __init__(self):
        super().__init__()
        self.in_head = False
        self.has_head = self.has_body = False
        self.template_depth = 0
        self.base = None
        self.canonicals = []
        self.alternates = defaultdict(list)
        self.rules = []
        self.content = defaultdict(list)
        self.outline = []
        self.descriptions = []
        self.images = dict(count=0, missing_alt=0, empty_alt=0)
        self.anchors = []
        self.anchor = None
        self.capture = None

    def handle_starttag(self, tag, attrs):
        if tag == "template":
            self.template_depth += 1
        if self.template_depth or tag in ("script", "style"):
            return
        a = {key: (val or "").strip() for key, val in attrs}
        if tag == "head":
            self.has_head = self.in_head = True
        elif tag == "body":
            self.has_body = True
            self.in_head = False
        elif tag == "meta" and self.in_head and a.get("name", "").lower() == "description":
            self.descriptions.append(a.get("content", ""))
        elif tag == "meta" and a.get("name", "").lower() in ("robots", "googlebot", "yandex"):
            self.rules.append((a["name"].lower(), a.get("content", "")))
        elif tag == "base" and not self.has_body and self.base is None:
            self.base = a.get("href")
        elif tag == "link" and self.in_head:
            relations = a.get("rel", "").lower().split()
            if "canonical" in relations:
                self.canonicals.append(a.get("href", ""))
            if "alternate" in relations and a.get("hreflang"):
                self.alternates[a["hreflang"].lower()].append(a.get("href", ""))
        elif (tag == "title" and self.in_head) or (re.fullmatch(r"h[1-6]", tag) and self.has_body):
            self.capture = tag
            if tag != "title":
                self.outline.append((tag, len(self.content[tag])))
            self.content[tag].append("")
        elif tag == "a":
            self.anchor = None
            if a.get("href") and not a["href"].startswith("#"):
                self.anchor = dict(href=a["href"], content="", rel=sorted(set(a.get("rel", "").lower().split())),
                                   fallback=a.get("aria-label") or a.get("title", ""))
                self.anchors.append(self.anchor)
        elif tag == "img":
            self.images["count"] += 1
            self.images["missing_alt"] += "alt" not in a
            self.images["empty_alt"] += a.get("alt") == ""
            if self.anchor and a.get("alt"):
                self.anchor["content"] += " " + a["alt"] + " "

    def handle_data(self, data):
        if self.template_depth or self.cdata_elem in ("script", "style"):
            return
        if self.capture:
            self.content[self.capture][-1] += data
        if self.anchor:
            self.anchor["content"] += data

    def handle_endtag(self, tag):
        if tag == "template":
            self.template_depth = max(0, self.template_depth - 1)
        if not self.template_depth:
            if tag == "head":
                self.in_head = False
            if tag == self.capture:
                self.capture = None
            if tag == "a":
                self.anchor = None

    def links(self, url):
        base = urljoin(url, self.base or "")
        for item in self.anchors:
            try:
                target = link_url(urljoin(base, item["href"]))
            except ValueError:
                continue
            if target:
                anchor = " ".join(item["content"].split()) or item["fallback"]
                yield dict(url=target, anchor=anchor, rel=item["rel"])


def link_url(value):
    """Keep distinct paths and query strings. Fragments identify the same landing page."""
    if not isinstance(value, str):
        return None
    clean = urldefrag(value).url
    if not http_url(clean):
        return None
    parsed = urlsplit(clean)
    host = parsed.hostname.rstrip(".").encode("idna").decode("ascii")
    if ":" in host:
        host = f"[{host}]"
    if parsed.port and parsed.port != {"https": 443, "http": 80}[parsed.scheme]:
        host += f":{parsed.port}"
    return parsed._replace(netloc=host, path=parsed.path or "/").geturl()


def parse_markup(html):
    markup = Markup()
    try:
        markup.feed(html)
        markup.close()
    except (ValueError, AssertionError) as exc:
        raise ValueError("Не удалось разобрать HTML") from exc
    return markup


def page_details(markup, url):
    review, headings, seen = [], [], set()
    previous = 0
    for tag, idx in markup.outline:
        level = int(tag[1])
        text = " ".join(markup.content[tag][idx].split())
        headings.append(dict(level=level, text=text))
        if level > previous + 1:
            review.append(dict(code="heading-skip", position=len(headings), previous=previous, level=level))
        key = level, text.casefold()
        if not text:
            review.append(dict(code="empty-heading", position=len(headings)))
        elif key in seen:
            review.append(dict(code="repeated-heading", position=len(headings)))
        seen.add(key)
        previous = level
    if len(markup.descriptions) != 1 or not markup.descriptions[0]:
        review.append(dict(code="description", count=len(markup.descriptions)))
    if markup.images["missing_alt"]:
        review.append(dict(code="missing-alt", count=markup.images["missing_alt"]))
    links = list(markup.links(url))
    for link in links:
        if not link["anchor"]:
            review.append(dict(code="empty-anchor", url=link["url"]))
    return dict(titles=markup.content["title"], descriptions=markup.descriptions, headings=headings,
                images=markup.images, links=links, incoming_from=[], review=review)


def connect_pages(results, captured):
    """Only make claims about the supplied sample. Do not fetch any destination."""
    hosts = {urlsplit(link_url(p["url"])).hostname for p in results}
    statuses = {link_url(url): p["status"] for url, p in captured.items()}
    incoming, occurrences = defaultdict(set), defaultdict(set)
    pages = {p["url"]: p["on_page"] for p in results if p["on_page"] is not None}
    for url, detail in pages.items():
        source = link_url(url)
        for link in detail["links"]:
            target = link["url"]
            link.update(internal=urlsplit(target).hostname in hosts, status=statuses.get(target))
            if target != source and captured[url]["status"] == 200 and link["internal"]:
                incoming[target].add(url)
        h1 = [h["text"] for h in detail["headings"] if h["level"] == 1]
        for name, values in (("title", detail["titles"]), ("description", detail["descriptions"]), ("h1", h1)):
            for value in values:
                if value.strip():
                    occurrences[name, " ".join(value.casefold().split())].add(url)
    for url, detail in pages.items():
        detail["incoming_from"] = sorted(incoming[link_url(url)])
    for (name, _), urls in occurrences.items():
        if len(urls) > 1:
            for url in urls:
                pages[url]["review"].append(dict(code="duplicate-" + name, count=len(urls)))


def blocked_targets(rules, targets, *, header=False):
    """One HTTP header can have multiple directives scoped to a specific crawler."""
    blocked = set()
    for agent, directives in rules:
        for part in directives.lower().split(","):
            match = re.match(r"^\s*([\w*-]+)\s*:\s*(.*)", part)
            if header and match and match[1] not in ("unavailable_after", "max-snippet", "max-image-preview",
                                          "max-video-preview"):
                agent, part = match.groups()
            if {"noindex", "none"}.intersection(part.split()):
                blocked.update(targets if agent in ("robots", "*") else targets.intersection({agent}))
    return sorted(blocked)


def inspect(page, translations, targets):
    url = page["url"]
    issues = []

    def issue(code, level="block", **details):
        issues.append(dict(code=code, level=level, **details))

    status = page["status"]
    if status != 200:
        issue("http", "unknown" if status is None else "block", found=status, expected=200)
    for agent, state in sorted(page["crawl"].items()):
        if state != "allowed":
            issue("crawl", "unknown" if state == "unknown" else "block", target=agent, found=state)
    indexers = targets - {"oai-searchbot"}
    if page["x_robots_tag"] is None:
        if indexers:
            issue("headers", "unknown")
    else:
        rules = [("robots", value) for value in page["x_robots_tag"]]
        for target in blocked_targets(rules, indexers, header=True):
            issue("header-noindex", target=target)
    if not page["html"]:
        issue("html", "unknown")
        return issues, None
    markup = parse_markup(page["html"])
    if not markup.has_head or not markup.has_body or markup.template_depth:
        issue("document", "unknown")
    for target in blocked_targets(markup.rules, indexers):
        issue("meta-noindex", target=target)
    base = urljoin(url, markup.base or "")
    canonical = [urljoin(base, value) if value else "" for value in markup.canonicals]
    if canonical != [url]:
        issue("canonical", expected=url, found=canonical)
    if len(translations) > 1:
        for lang, expected in translations.items():
            found = markup.alternates.get(lang, [])
            if found != [expected]:
                issue("alternate", lang=lang, expected=expected, found=found)
    for tag, code in (("title", "title"), ("h1", "heading")):
        texts = markup.content[tag]
        if len(texts) != 1 or not texts[0].strip():
            issue(code, "review", count=len(texts))
    return issues, page_details(markup, url)


def review_pages(snapshot):
    targets, expected, pages = snapshot["targets"], snapshot["expected"], snapshot["pages"]
    if not (isinstance(targets, list) and targets and all(isinstance(t, str) and t in ENGINES for t in targets)
            and len(targets) == len(set(targets)) and isinstance(pages, list)
            and isinstance(expected, list) and expected):
        raise ValueError("Нужны целевые роботы и страницы")
    clusters = defaultdict(dict)
    seen = set()
    for p in expected:
        if not isinstance(p, dict) or set(p) != {"url", "lang", "group"}:
            raise ValueError("Нужны url, lang и group для каждой ожидаемой страницы")
        group, lang, url = p["group"], p["lang"], p["url"]
        if not (http_url(url) and url not in seen and isinstance(group, str) and group.strip() == group and group
                and isinstance(lang, str) and re.fullmatch(r"[a-zA-Z]{2,3}(-[a-zA-Z0-9]+)*", lang)
                and lang.lower() not in clusters[group]):
            raise ValueError("Проверьте URL и уникальность языковой версии в группе")
        seen.add(url)
        clusters[group][lang.lower()] = url
    captured = {}
    for p in pages:
        if not isinstance(p, dict) or set(p) != set("url status html x_robots_tag crawl".split()):
            raise ValueError("Нужны url, status, html, x_robots_tag, crawl")
        if not isinstance(p["url"], str) or p["url"] not in seen or p["url"] in captured:
            raise ValueError("Повторная или незапланированная страница")
        captured[p["url"]] = p
        status, headers, crawl = p["status"], p["x_robots_tag"], p["crawl"]
        if not ((status is None or (type(status) is int and 100 <= status <= 599))
                and (p["html"] is None or isinstance(p["html"], str))
                and (headers is None or (isinstance(headers, list)
                     and all(isinstance(v, str) and v.strip() for v in headers)))
                and isinstance(crawl, dict) and set(crawl) == set(targets)
                and all(v in ("allowed", "blocked", "unknown") for v in crawl.values())):
            raise ValueError("Проверьте статус, HTML, заголовки и доступ роботов")
    results = []
    for p in expected:
        page = captured.get(p["url"])
        if page is None:
            issues, detail = [dict(code="missing", level="unknown")], None
        else:
            issues, detail = inspect(page, clusters[p["group"]], set(targets))
        results.append(dict(p, issues=issues, on_page=detail))
    connect_pages(results, captured)
    levels = {i["level"] for p in results for i in p["issues"]}
    status = "blocked" if "block" in levels else "incomplete" if "unknown" in levels else "clear"
    return dict(date=snapshot["date"], targets=targets, status=status, pages=results)
