"""Public research feeds and references found in curated newsletters. No credentials."""

from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunparse


TRACKING_PARAMS = {"ref", "source", "fbclid", "gclid", "mc_cid", "mc_eid"}
PAPER_ID = r"(\d{4}\.\d{4,5})(?:v\d+)?"


def reference(url):
    """Return platform, original link and stable identity without getting the linked page."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("https", "http"):
        return None
    host = parts.netloc.lower().removeprefix("www.")
    if host in ("x.com", "twitter.com", "mobile.twitter.com"):
        match = re.fullmatch(r"/([A-Za-z0-9_]{1,15})/status/([0-9]+)(?:/(?:photo|video)/\d+)?/?", parts.path)
        if match:
            handle, post = match.groups()
            return "x", f"https://x.com/{handle}/status/{post}", f"https://x.com/i/status/{post}"
    if host in ("reddit.com", "old.reddit.com"):
        match = re.match(r"/(?:r/([A-Za-z0-9_]+)/)?comments/([A-Za-z0-9]+)(?:/|$)", parts.path)
        if match:
            sub, post = match.groups()
            prefix = f"r/{sub}/" if sub else ""
            return ("reddit", f"https://www.reddit.com/{prefix}comments/{post}/",
                    f"https://reddit.com/comments/{post.lower()}")
    return None


def paper_identity(url):
    parsed = urlsplit(url)
    host = parsed.netloc.lower().removeprefix("www.")
    if host in ("arxiv.org", "export.arxiv.org"):
        match = re.fullmatch(r"/(?:abs|pdf)/" + PAPER_ID + r"(?:\.pdf)?/?", parsed.path)
    elif host == "huggingface.co":
        match = re.fullmatch("/papers/" + PAPER_ID + "/?", parsed.path)
    else:
        return None
    if match:
        return "https://arxiv.org/abs/" + match.group(1)
    return None


def normalize_url(url: str) -> str:
    """Normalize URL for reliable cross-source deduplication."""
    if not url:
        return ""
    social = reference(url)
    if social:
        return social[2]
    paper = paper_identity(url)
    if paper:
        return paper
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = parsed.path.rstrip("/") or "/"
    filtered_qs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    query = urlencode(sorted(filtered_qs))
    return urlunparse((scheme, netloc, path, "", query, ""))


def source_order(item):
    """Prefer the original work, then curated metadata, then discussion threads."""
    if item.get("discussion_url") or (item.get("discovered_via") and not item.get("published_at")):
        return (3, item["source_id"])
    if item["source_type"] == "research" and not item.get("discovered_via"):
        return (0, item["source_id"])
    if item["source_type"] in ("research", "social_reference"):
        return (1, item["source_id"])
    return (2, item["source_id"])


def distinguish_discussion(item):
    """A discussion can supply a link and discovery date, but not the original's date."""
    if item["source_type"] in ("social_reference", "research"):
        return
    social = reference(item["url"])
    paper = paper_identity(item["url"])
    discussion = item.get("discussion_url")
    if not (social or paper or (discussion and discussion != item["url"])):
        return
    if not item.get("discovered_via"):
        item["discovered_via"] = [dict(source=item["source_name"], date=item.get("published_at"),
                                       url=discussion or item["url"])]
    item["published_at"] = None
    if social:
        item["source_type"] = "social_reference"
        item["url"] = social[1]
    elif paper:
        item["source_type"] = "research"
        item["url"] = paper


class PostLinks(HTMLParser):
    """Collect original post links with the paragraph in which the editor cited them."""

    def __init__(self):
        super().__init__()
        self.posts = {}
        self.links = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            link = reference(dict(attrs).get("href") or "")
            if link:
                self.links.append(link)

    def handle_data(self, data):
        self.text.append(data)

    def handle_endtag(self, tag):
        if tag in ("p", "li", "div", "blockquote", "h2", "h3"):
            self.flush()

    def flush(self):
        if self.links:
            snippet = " ".join("".join(self.text).split())[:240]
            for site, url, key in self.links:
                self.posts.setdefault(key, (site, url, snippet))
        self.links.clear()
        self.text.clear()


def social_records(body, parent):
    parser = PostLinks()
    parser.feed(body)
    parser.close()
    parser.flush()
    for site, link, snippet in parser.posts.values():
        platform = "X" if site == "x" else "Reddit"
        yield dict(source_id=site, source_name=f"{platform} · {parent['source_name']}",
                   source_type="social_reference", category="oss_community",
                   title=f"{platform} · {snippet or parent['title']}"[:180], url=link,
                   published_at=None, score=None, snippet=snippet,
                   discovered_via=[dict(source=parent["source_name"], url=parent["url"],
                                        date=parent["published_at"])])


def hf_urls(now, cutoff):
    """One public Daily Papers page per UTC date, and one snapshot of trending models."""
    base = "https://huggingface.co/api"
    yield "hf_models", f"{base}/models?sort=trendingScore&limit=100"
    for offset in range((now.date() - cutoff.date()).days + 1):
        day = now.date() - timedelta(days=offset)
        yield f"hf_papers_{day}", f"{base}/daily_papers?date={day}&limit=100"


def publication_time(raw):
    """Only explicit ISO offsets make an original publication safe to age out."""
    if not isinstance(raw, str):
        return None
    try:
        value = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    return None


def hf_records(raw, models, cutoff, now, parse_dt, clean_text):
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError("Invalid Hugging Face response")
    items = []
    for row in rows:
        if models:
            created = parse_dt(row["createdAt"])
            name = row["id"]
            if not created or not re.fullmatch(r"[\w-][\w.-]*/[\w-][\w.-]*", name):
                raise ValueError("Invalid model metadata")
            if row.get("private") or not cutoff <= created <= now:
                continue
            items.append(dict(source_id="hf_models", source_name="Hugging Face · Trending",
                              source_type="model", category="ai_agents", title=name,
                              url=f"https://huggingface.co/{name}", published_at=created.isoformat(),
                              score=int(row.get("likes") or 0),
                              snippet=clean_text(row.get("pipeline_tag") or "Model card")))
        else:
            paper = row["paper"]
            submitted = parse_dt(paper["submittedOnDailyAt"])
            published = publication_time(paper.get("publishedAt"))
            match = re.fullmatch(PAPER_ID, paper["id"])
            if not match or not submitted or not paper.get("title"):
                raise ValueError("Invalid paper metadata")
            if not cutoff <= submitted <= now:
                continue
            paper_id = match.group(1)
            items.append(dict(source_id="hf_papers", source_name="Hugging Face · Daily Papers",
                              source_type="research", category="ai_agents",
                              title=clean_text(paper["title"], limit=180), url=f"https://arxiv.org/abs/{paper_id}",
                              published_at=published.isoformat() if published else None,
                              score=int(paper.get("upvotes") or 0), snippet=clean_text(paper.get("summary")),
                              discovered_via=[dict(source="Hugging Face · Daily Papers",
                                                   url=f"https://huggingface.co/papers/{paper_id}",
                                                   date=submitted.isoformat())]))
    return items
