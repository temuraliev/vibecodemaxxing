#!/usr/bin/env python3
"""Collect public Tech Radar sources and merge equivalent article and post links."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import gzip
import html
import json
from pathlib import Path
import re
import ssl
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode
import urllib.request
import xml.etree.ElementTree as ET

from radar_editor import BATCH_SIZE
from radar_screen import screen_reason
from radar_sources import (distinguish_discussion, hf_records, hf_urls, normalize_url,
                           social_records, source_order)

USER_AGENT = "VibecodeRadar/1.0"
HTTP_TIMEOUT = 10
PRIORITY_SOURCES = {"antigravity_changelog", "claude_code_releases", "mcp_spec_releases"}


def local_tag(tag: str) -> str:
    """Strip XML namespace prefix from a tag name."""
    return tag.split("}", 1)[1] if "}" in tag else tag


def clean_text(raw: Optional[str], limit: int = 240) -> str:
    """Strip HTML tags, unescape entities, collapse whitespace, and cap length."""
    if not raw:
        return ""
    no_tags = re.sub(r"<[^>]+>", " ", raw)
    unescaped = html.unescape(no_tags)
    collapsed = re.sub(r"\s+", " ", unescaped).strip()
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + "…"


def parse_dt(raw: Optional[str]) -> Optional[datetime]:
    """Parse RFC 2822, ISO-8601 (Python 3.9 safe), or 'Month D, YYYY' into UTC datetime."""
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None

    # ISO-8601 handling compatible with Python 3.9 (no native trailing 'Z')
    iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass

    # RFC 2822 (RSS pubDate)
    try:
        dt = parsedate_to_datetime(text)
        if dt is not None:
            return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        pass

    # Human date formats such as 'December 3, 2026' or 'Dec 3, 2026'
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def http_get(url: str, headers: Optional[Dict[str, str]] = None) -> bytes:
    """Perform a GET request with standard User-Agent, gzip handling, and timeout."""
    req_headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT, context=ctx) as resp:
        data = resp.read()
        encoding = (resp.headers.get("Content-Encoding") or "").lower()
        if encoding == "gzip" or data[:2] == b"\x1f\x8b":
            return gzip.decompress(data)
        return data


def get_gh_token() -> Optional[str]:
    """Read GitHub token via gh CLI if available; fail silently otherwise."""
    try:
        res = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        token = res.stdout.strip()
        return token if res.returncode == 0 and token else None
    except (OSError, subprocess.SubprocessError):
        return None


def child_text(elem: ET.Element, names: Tuple[str, ...]) -> str:
    """Find first direct child matching any local tag name and return stripped text."""
    for child in elem:
        if local_tag(child.tag) in names and child.text:
            return child.text.strip()
    return ""


def parse_feed(feed_cfg: Dict[str, Any], cutoff: datetime) -> List[Dict[str, Any]]:
    """Fetch and parse an RSS 2.0 or Atom feed."""
    raw = http_get(feed_cfg["url"])
    root = ET.fromstring(raw)
    root_name = local_tag(root.tag).lower()
    if root_name not in ("rss", "rdf", "feed"):
        raise ValueError("Expected RSS or Atom")
    items: List[Dict[str, Any]] = []
    max_items = int(feed_cfg.get("max_items", 10))
    now = datetime.now(timezone.utc)
    kind = feed_cfg.get("kind", "official_feed")

    if root_name == "rss" or root_name == "rdf":
        nodes = [el for el in root.iter() if local_tag(el.tag) == "item"]
        is_atom = False
    else:
        nodes = [el for el in root.iter() if local_tag(el.tag) == "entry"]
        is_atom = True

    publications = 0
    dated = False
    for node in nodes:
        if publications >= max_items:
            break
        title = clean_text(child_text(node, ("title",)), limit=180)
        if not title:
            continue

        link = ""
        if not is_atom:
            link = child_text(node, ("link", "guid"))
        else:
            fallback_href = ""
            for child in node:
                if local_tag(child.tag) == "link":
                    href = (child.attrib.get("href") or "").strip()
                    rel = (child.attrib.get("rel") or "alternate").strip()
                    if href and rel == "alternate":
                        link = href
                        break
                    if href and not fallback_href:
                        fallback_href = href
            if not link:
                link = fallback_href or child_text(node, ("id",))

        if not link or not link.startswith(("http://", "https://")):
            continue

        published = child_text(node, ("published", "pubDate", "date"))
        dt = parse_dt(published or child_text(node, ("updated",)))
        if not dt:
            continue
        dated = True
        if not cutoff <= dt <= now:
            continue

        snippet_raw = child_text(node, ("summary", "description", "content", "encoded"))
        if kind == "video" and not snippet_raw:
            snippet_raw = next((el.text for el in node.iter() if local_tag(el.tag) == "description"), "")
        items.append(
            {
                "source_id": feed_cfg["id"],
                "source_name": feed_cfg["name"],
                "source_type": kind,
                "category": feed_cfg["category"],
                "title": title,
                "url": link,
                "published_at": dt.isoformat() if published else None,
                "score": None,
                "snippet": clean_text(snippet_raw, limit=240),
            }
        )
        if not published:
            items[-1]["discovered_via"] = [
                dict(source=feed_cfg["name"], url=link, date=dt.isoformat())]
        publications += 1
        if feed_cfg.get("social_links"):
            body = child_text(node, ("encoded", "content")) or snippet_raw
            items.extend(social_records(body, items[-1]))
    if nodes and not dated:
        raise ValueError("No readable dated publications in feed")
    return items


def fetch_hugging_face(url, models, cutoff, now):
    return hf_records(http_get(url), models, cutoff, now, parse_dt, clean_text)


def parse_antigravity_changelog(cfg: Dict[str, Any], cutoff: datetime) -> List[Dict[str, Any]]:
    """Parse release entries from Antigravity's markdown changelog."""
    if not cfg.get("enabled"):
        return []
    text = http_get(cfg["url"]).decode("utf-8", errors="replace")
    lines = text.splitlines()
    items: List[Dict[str, Any]] = []
    product = "Antigravity"
    i = 0
    release_re = re.compile(r"^###\s+\[([^\]]+)\]\(([^)\s]+)")

    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("## "):
            product = line[3:].strip()
            i += 1
            continue

        m = release_re.match(line)
        if not m:
            i += 1
            continue

        version = m.group(1).strip()
        rel_path = m.group(2).strip()
        full_url = (
            rel_path
            if rel_path.startswith(("http://", "https://"))
            else f"https://antigravity.google{rel_path}"
        )

        # Look ahead for date, headline, and summary paragraph
        dt: Optional[datetime] = None
        headline = ""
        summary_parts: List[str] = []
        j = i + 1
        while j < len(lines):
            nxt = lines[j].strip()
            if nxt.startswith("## ") or release_re.match(nxt):
                break
            if nxt in ("Latest", "") or nxt.startswith("**"):
                if nxt.startswith("**"):
                    break
                j += 1
                continue
            if dt is None:
                parsed = parse_dt(nxt)
                if parsed is not None:
                    dt = parsed
                    j += 1
                    continue
            if nxt.startswith("### "):
                headline = nxt[4:].strip()
                j += 1
                continue
            if not summary_parts:
                summary_parts.append(nxt)
                j += 1
                continue
            break

        if dt is None or dt >= cutoff:
            title_tail = f" — {headline}" if headline else ""
            items.append(
                {
                    "source_id": "antigravity_changelog",
                    "source_name": f"Antigravity Changelog ({product})",
                    "source_type": "official_changelog",
                    "category": cfg.get("category", "ai_agents"),
                    "title": f"{product} {version}{title_tail}",
                    "url": full_url,
                    "published_at": dt.isoformat() if dt else None,
                    "score": None,
                    "snippet": clean_text(" ".join(summary_parts), limit=240),
                }
            )
        i = j
    return items


def fetch_hacker_news(cfg: Dict[str, Any], cutoff: datetime) -> List[Dict[str, Any]]:
    """Fetch high-signal recent Hacker News stories via Algolia API."""
    if not cfg.get("enabled"):
        return []
    min_points = int(cfg.get("min_points", 120))
    max_items = int(cfg.get("max_items", 20))
    cutoff_ts = int(cutoff.timestamp())
    url = (
        "https://hn.algolia.com/api/v1/search_by_date"
        f"?tags=story&numericFilters=points>={min_points},created_at_i>={cutoff_ts}"
        f"&hitsPerPage={max_items}"
    )
    payload = json.loads(http_get(url).decode("utf-8"))
    items: List[Dict[str, Any]] = []
    for hit in payload.get("hits", []):
        obj_id = hit.get("objectID")
        hn_url = f"https://news.ycombinator.com/item?id={obj_id}" if obj_id else ""
        story_url = hit.get("url") or hn_url
        if not story_url:
            continue
        dt = parse_dt(hit.get("created_at"))
        items.append(
            {
                "source_id": "hacker_news",
                "source_name": "Hacker News",
                "source_type": "community",
                "category": cfg.get("category", "oss_community"),
                "title": clean_text(hit.get("title"), limit=180),
                "url": story_url,
                "discussion_url": hn_url,
                "published_at": dt.isoformat() if dt else None,
                "score": int(hit.get("points") or 0),
                "snippet": f"HN points: {hit.get('points', 0)}, comments: {hit.get('num_comments', 0)} ({hn_url})",
            }
        )
    return items


def fetch_lobsters(cfg: Dict[str, Any], cutoff: datetime) -> List[Dict[str, Any]]:
    """Fetch hottest Lobste.rs stories matching allowed tags and score threshold."""
    if not cfg.get("enabled"):
        return []
    min_score = int(cfg.get("min_score", 15))
    max_items = int(cfg.get("max_items", 15))
    allowed_tags = set(cfg.get("allowed_tags", []))
    stories = json.loads(http_get("https://lobste.rs/hottest.json").decode("utf-8"))
    items: List[Dict[str, Any]] = []
    for story in stories:
        if len(items) >= max_items:
            break
        score = int(story.get("score") or 0)
        if score < min_score:
            continue
        tags = set(story.get("tags") or [])
        if allowed_tags and not (tags & allowed_tags):
            continue
        dt = parse_dt(story.get("created_at"))
        if dt and dt < cutoff:
            continue
        story_url = story.get("url") or story.get("comments_url") or ""
        if not story_url:
            continue
        items.append(
            {
                "source_id": "lobsters",
                "source_name": "Lobste.rs",
                "source_type": "community",
                "category": cfg.get("category", "oss_community"),
                "title": clean_text(story.get("title"), limit=180),
                "url": story_url,
                "discussion_url": story.get("comments_url"),
                "published_at": dt.isoformat() if dt else None,
                "score": score,
                "snippet": f"Tags: {', '.join(sorted(tags))}; comments: {story.get('comment_count', 0)}",
            }
        )
    return items


def fetch_github_query(
    query_cfg: Dict[str, Any], window_days: int, gh_token: Optional[str]
) -> List[Dict[str, Any]]:
    """Fetch recently created, fast-growing GitHub repositories for one query."""
    since_date = (datetime.now(timezone.utc) - timedelta(days=window_days)).strftime("%Y-%m-%d")
    min_stars = int(query_cfg.get("min_stars", 60))
    max_items = int(query_cfg.get("max_items", 10))
    q_expr = f"{query_cfg['q'].strip()} stars:>={min_stars} created:>={since_date}"
    qs = urlencode(
        {
            "q": q_expr,
            "sort": "stars",
            "order": "desc",
            "per_page": str(max_items),
        }
    )
    headers = {"Accept": "application/vnd.github+json"}
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"

    payload = json.loads(
        http_get(f"https://api.github.com/search/repositories?{qs}", headers=headers).decode("utf-8")
    )
    items: List[Dict[str, Any]] = []
    for repo in payload.get("items", []):
        stars = int(repo.get("stargazers_count") or 0)
        lang = repo.get("language") or "unknown"
        desc = clean_text(repo.get("description"), limit=200)
        items.append(
            {
                "source_id": query_cfg["name"],
                "source_name": "GitHub Trending",
                "source_type": "github_repo",
                "category": query_cfg.get("category", "oss_community"),
                "title": f"{repo.get('full_name')} ({stars}★, {lang})",
                "url": repo.get("html_url"),
                "published_at": repo.get("created_at"),
                "score": stars,
                "snippet": desc or "No description provided.",
            }
        )
    return items


AI_TRENDING_TOKENS = (
    "agent",
    "skill",
    "mcp",
    "llm",
    "claude",
    "gemini",
    "harness",
    "ai",
    "cursor",
    "antigravity",
    "openui",
)


def fetch_github_trending_page(
    page_cfg: Dict[str, Any], mode: str, now: datetime
) -> List[Dict[str, Any]]:
    """Fetch live GitHub Trending HTML (daily or weekly) to catch spiking existing/new repos."""
    since = "daily" if mode == "daily" else "weekly"
    lang = (page_cfg.get("language") or "").strip().lower()
    url = (
        f"https://github.com/trending/{lang}?since={since}"
        if lang
        else f"https://github.com/trending?since={since}"
    )
    html_body = http_get(url).decode("utf-8", errors="ignore")
    articles = re.findall(r'<article class="Box-row">(.*?)</article>', html_body, re.S)
    max_items = int(page_cfg.get("max_items", 12))
    items: List[Dict[str, Any]] = []

    for art in articles[:max_items]:
        m_repo = re.search(r'<h2[^>]*>.*?href="/([^/\s"]+/[^/\s"]+)"', art, re.S)
        if not m_repo:
            continue
        repo = m_repo.group(1).strip()

        m_lang = re.search(r'itemprop="programmingLanguage"[^>]*>([^<]+)<', art)
        lang_str = m_lang.group(1).strip() if m_lang else ""

        m_stars = re.search(r"([\d,]+)\s+stars\s+(today|this week)", art)
        gain = int(m_stars.group(1).replace(",", "")) if m_stars else 0
        period_label = m_stars.group(2) if m_stars else ("today" if since == "daily" else "this week")

        m_desc = re.search(r'<p class="col-9[^"]*">(.*?)</p>', art, re.S)
        desc = clean_text(m_desc.group(1), limit=220) if m_desc else ""

        haystack = f"{repo} {desc}".lower()
        if any(tok in haystack for tok in AI_TRENDING_TOKENS):
            category = "ai_agents"
        else:
            category = page_cfg.get("category", "oss_community")

        meta_parts = []
        if gain:
            meta_parts.append(f"+{gain}★ {period_label}")
        if lang_str:
            meta_parts.append(lang_str)
        title_suffix = f" ({', '.join(meta_parts)})" if meta_parts else ""

        items.append(
            {
                "source_id": page_cfg["name"],
                "source_name": "GitHub Trending",
                "source_type": "github_trending",
                "category": category,
                "title": f"{repo}{title_suffix}",
                "url": f"https://github.com/{repo}",
                "published_at": None,
                "discovered_via": [dict(source="GitHub Trending", url=url, date=now.isoformat())],
                "score": gain,
                "snippet": desc or "Trending repository on GitHub.",
            }
        )
    return items


def load_seen(path: Path) -> Dict[str, Dict[str, str]]:
    """Never overwrite a temporarily unreadable history with an empty map."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"daily": {}, "weekly": {}}
    for mode in ("daily", "weekly"):
        if not isinstance(data, dict) or not isinstance(data.get(mode), dict):
            raise ValueError("Invalid Radar history")
        if not all(isinstance(stamp, str) for stamp in data[mode].values()):
            raise ValueError("Invalid Radar history timestamp")
    return data


def save_seen(path: Path, seen: Dict[str, Dict[str, str]], now: datetime) -> None:
    """Persist seen URLs atomically, pruning entries older than 60 days."""
    prune_before = now - timedelta(days=60)
    cleaned: Dict[str, Dict[str, str]] = {}
    for mode_key in ("daily", "weekly"):
        kept: Dict[str, str] = {}
        for url, ts_str in seen.get(mode_key, {}).items():
            dt = parse_dt(ts_str)
            if dt is None or dt >= prune_before:
                kept[url] = ts_str
        cleaned[mode_key] = kept

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(path)


def rank_key(item: Dict[str, Any], keywords: List[str]) -> Tuple[int, int, float]:
    """Compute sort priority: official changelogs & spiking GitHub trending first, then feeds/repos."""
    source_type = item.get("source_type")
    if item["source_id"] in PRIORITY_SOURCES or source_type == "official_changelog":
        tier = 3
    elif source_type == "github_trending":
        tier = 2
    elif source_type in ("official_feed", "github_repo"):
        tier = 1
    else:
        tier = 0
    haystack = f"{item['title']} {item['snippet']}".lower()
    kw_hits = sum(1 for kw in keywords if kw in haystack)
    via = item.get("discovered_via", [])
    dt = parse_dt(max((ref["date"] for ref in via if ref.get("date")), default=item.get("published_at")))
    ts = dt.timestamp() if dt else 0.0
    score_bonus = float(item.get("score") or 0) * 10.0
    return (tier, kw_hits, ts + score_bonus)


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Fetch and deduplicate tech radar sources.")
    parser.add_argument("--mode", choices=("daily", "weekly"), default="daily")
    parser.add_argument("--hours", type=int, default=None)
    parser.add_argument("--max-items", type=int, help="Optional manual limit after deduplication")
    parser.add_argument("--sources", type=Path, default=repo_root / "radar" / "sources.json")
    parser.add_argument("--state-dir", type=Path, default=repo_root / ".radar-state")
    parser.add_argument("--dry-run", action="store_true", help="Do not update seen.json")
    args = parser.parse_args()

    hours = args.hours if args.hours is not None else (36 if args.mode == "daily" else 168)
    if args.max_items is not None and args.max_items < 0:
        parser.error("--max-items must be non-negative")

    try:
        cfg = json.loads(args.sources.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": f"Failed to read sources config: {exc}"}))
        return 1

    seen_path = args.state_dir / "seen.json"
    try:
        seen = load_seen(seen_path)
    except (OSError, ValueError):
        print(json.dumps({"error": "Radar history unavailable. Check seen.json before retrying."}))
        return 1

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=hours)
    gh_cfg = cfg.get("github_trending") or {}
    gh_window = int((gh_cfg.get("window_days") or {}).get(args.mode, 10 if args.mode == "daily" else 14))
    gh_token = get_gh_token() if gh_cfg.get("enabled") else None

    tasks: List[Tuple[str, Any, Tuple[Any, ...]]] = []
    for feed in cfg.get("rss_feeds", []):
        if feed.get("enabled", True) is False:
            continue
        tasks.append((feed["id"], parse_feed, (feed, cutoff)))
    if (cfg.get("hugging_face") or {}).get("enabled"):
        for source_id, url in hf_urls(now, cutoff):
            tasks.append((source_id, fetch_hugging_face, (url, source_id == "hf_models", cutoff, now)))
    if (cfg.get("antigravity_changelog") or {}).get("enabled"):
        tasks.append(("antigravity_changelog", parse_antigravity_changelog, (cfg["antigravity_changelog"], cutoff)))
    if (cfg.get("hacker_news") or {}).get("enabled"):
        tasks.append(("hacker_news", fetch_hacker_news, (cfg["hacker_news"], cutoff)))
    if (cfg.get("lobsters") or {}).get("enabled"):
        tasks.append(("lobsters", fetch_lobsters, (cfg["lobsters"], cutoff)))
    if gh_cfg.get("enabled"):
        for p_cfg in gh_cfg.get("trending_pages", []):
            if p_cfg.get("enabled", True) is False:
                continue
            tasks.append((p_cfg["name"], fetch_github_trending_page, (p_cfg, args.mode, now)))
        for q_cfg in gh_cfg.get("queries", []):
            if q_cfg.get("enabled", True) is False:
                continue
            tasks.append((q_cfg["name"], fetch_github_query, (q_cfg, gh_window, gh_token)))

    fetched: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []

    with ThreadPoolExecutor(max_workers=8) as pool:
        future_map = {pool.submit(fn, *fn_args): src_id for src_id, fn, fn_args in tasks}
        for fut in as_completed(future_map):
            src_id = future_map[fut]
            try:
                fetched.extend(fut.result())
            except Exception as exc:
                errors.append({"source": src_id, "error": str(exc)})

    mode_seen = seen[args.mode]
    # Older installs recorded literal post, version and PDF URLs. Match those
    # aliases in memory without rewriting history or changing its timestamps.
    seen_keys = set(mode_seen)
    for old_url in mode_seen:
        try:
            seen_keys.add(normalize_url(old_url))
        except ValueError:
            continue

    exclude_keywords = [str(k).lower() for k in cfg.get("exclude_keywords", []) if str(k).strip()]
    fresh_items: List[Dict[str, Any]] = []
    batch_urls = {}
    now_iso = now.isoformat()

    # Completion order is arbitrary. Prefer direct articles to later mentions and
    # keep the references, even when both services found the same work.
    for item in sorted(fetched, key=source_order):
        if item.get("source_id") != "antigravity_changelog" and exclude_keywords:
            haystack = f"{item.get('title', '')} {item.get('snippet', '')}".lower()
            if any(kw in haystack for kw in exclude_keywords):
                continue
        try:
            distinguish_discussion(item)
            norm = normalize_url(item.get("url") or "")
        except ValueError:
            errors.append({"source": item["source_id"], "error": "Invalid article URL"})
            continue
        if not norm or norm in seen_keys:
            continue
        if norm in batch_urls:
            first = batch_urls[norm]
            for discovery in item.get("discovered_via", []):
                if discovery not in first.setdefault("discovered_via", []):
                    first["discovered_via"].append(discovery)
            continue
        batch_urls[norm] = item
        item["normalized_url"] = norm
        fresh_items.append(item)

    keywords = [str(k).lower() for k in cfg.get("keywords_boost", [])]
    fresh_items.sort(key=lambda it: rank_key(it, keywords), reverse=True)
    selected = fresh_items[:args.max_items]
    screened_out = Counter(reason for item in selected if (reason := screen_reason(item, cutoff)))
    analysis_count = len(selected) - sum(screened_out.values())

    # A standalone fetch consumes all returned rows. The digest collects in dry-run mode.
    if not args.dry_run and selected:
        for it in selected:
            mode_seen[it["normalized_url"]] = now_iso
        save_seen(seen_path, seen, now)

    output = {
        "mode": args.mode,
        "generated_at": now_iso,
        "window_hours": hours,
        "total_fetched": len(fetched),
        "new_count": len(selected),
        "screened_out": screened_out,
        "analysis_count": analysis_count,
        "analysis_batches": (analysis_count + BATCH_SIZE - 1) // BATCH_SIZE,
        "errors": errors,
        "items": selected,
    }
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
