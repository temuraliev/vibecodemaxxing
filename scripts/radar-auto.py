#!/usr/bin/env python3
"""Generate scheduled drafts, then resume delivery from the last confirmed part."""

import argparse
from datetime import datetime, timedelta, timezone
import fcntl
import json
import tempfile
from pathlib import Path
import subprocess
import sys
from typing import Optional

from radar_delivery import TG_REPLY_MOD, ask_agent, atomic_text, deliver, find_agentapi, load_script, save_json
from radar_editor import BATCH_SIZE, digest_prompt, editorial_input, format_digest, read_batch
from radar_screen import screen_reason
import radar_evidence

REPO_ROOT = Path(__file__).resolve().parent.parent
DIGESTS_DIR = REPO_ROOT / "digests"
STATE_DIR = REPO_ROOT / ".radar-state"
STATE_FILE = STATE_DIR / "last-runs.json"
LOCK_FILE = STATE_DIR / "auto.lock"

ENV_FILE = TG_REPLY_MOD.DEFAULT_ENV_PATH
FETCH = load_script("radar-fetch")


def parse_iso(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def load_state():
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict):
        raise ValueError("Invalid delivery history")
    return state


def save_state(state):
    save_json(STATE_FILE, state)


def collect(mode):
    # The manual fetcher's behaviour stays unchanged. Defer recording URLs for
    # scheduled digests until delivery or a confirmed editorial decision.
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "radar-fetch.py"),
         "--mode", mode, "--state-dir", str(STATE_DIR), "--dry-run"],
        capture_output=True, text=True, timeout=120, check=True,
    )
    return json.loads(result.stdout)


def analyze_batch(mode, model, date, batch, previous, window, held, pages):
    agent = find_agentapi()
    if not agent:
        raise FileNotFoundError("Antigravity CLI")
    with tempfile.TemporaryDirectory(prefix="radar_") as folder:
        directory = Path(folder)
        sources = directory / "sources.json"
        save_json(sources, {"items": [editorial_input(item) for item in batch],
                            "previous": list(previous.values()),
                            "window_utc": [stamp.isoformat() for stamp in window]})
        title = f"Tech Radar {mode} · {date} · {batch[0]['id']}"
        raw = ask_agent(directory, agent, model, title, digest_prompt(mode, date, sources))

        def shorten(prompt):
            folder = directory / "short"
            folder.mkdir(mode=0o700)
            return ask_agent(folder, agent, model, title + " · кратко", prompt)

        return read_batch(raw, batch, previous, window=window, held=held, revise=shorten, pages=pages,
                          review=radar_evidence.reviewer(agent, model, title))


def remember(previous, stories):
    for story in stories:
        previous[story["id"]] = {key: story[key] for key in ("id", "title", "url")}


def make_digest(mode, model, date, *, deferred=None, exclude=()):
    data = collect(mode)
    end = parse_iso(data.get("generated_at")) or parse_iso(date).replace(hour=23, minute=59, second=59)
    window = (end - timedelta(hours=data.get("window_hours", 168 if mode == "weekly" else 36)), end)
    # Keep the original identifiers for citations and retries even when there are gaps.
    items = [dict(item, id=idx) for idx, item in enumerate(data["items"], 1)
             if item["normalized_url"] not in exclude and screen_reason(item, window[0]) is None]
    if not items:
        if data["errors"]:
            raise RuntimeError("No news could be verified")
        return "", []
    published, held, previous, pages = {}, [], {}, {}
    for start in range(0, len(items), BATCH_SIZE):
        batch = items[start:start + BATCH_SIZE]
        selected = analyze_batch(mode, model, date, batch, previous, window, held, pages)
        published.update(selected)
        remember(previous, selected.values())
        remember(previous, (entry["story"] for entry in held if entry["story"]))
    retryable = [entry for entry in held if entry["story"] or "item" in entry]
    if deferred is not None and retryable:
        deferred.update(items=retryable, previous=list(previous.values()),
                        window=[stamp.isoformat() for stamp in window])
    excluded = {url for entry in held for url in entry["urls"]}
    # A fully deferred issue is pending, not a confirmed quiet period.
    if not published and deferred:
        if data["errors"]:
            deferred["incomplete_collection"] = True
        text = ""
    else:
        text = format_digest(mode, date, published, bool(data["errors"] or held))
    return text, [item["normalized_url"] for item in items if item["normalized_url"] not in excluded]


def issue_archive(mode, date, update, backup=""):
    """Freeze the combined daily file before sending only the new chunks."""
    try:
        previous = (DIGESTS_DIR / f"{mode}-{date}.md").read_text(encoding="utf-8").rstrip()
    except FileNotFoundError:
        previous = backup
    if not update or update == previous or previous.endswith("\n\n" + update):
        return previous
    return "\n\n".join(filter(None, (previous, update)))


def retry_pages(state, key, now, model):
    """Retry link checks or unfinished analysis in the original issue, without a new collection."""
    retry = state["page_retries"][key]
    mode, date = retry["mode"], retry["date"]
    window = tuple(parse_iso(stamp) for stamp in retry["window"])
    previous = {row["id"]: row for row in retry["previous"]}
    ready, remaining, urls, pages = {}, [], [], {}
    stories = [entry["story"] for entry in retry["items"] if entry["story"]]
    outcomes = {}
    if stories:
        agent = find_agentapi()
        if not agent:
            raise FileNotFoundError("Antigravity CLI")
        verify = radar_evidence.reviewer(agent, model, f"Tech Radar {mode} · {date} · повтор")
        for start in range(0, len(stories), BATCH_SIZE):
            checked, _, _ = radar_evidence.assess(stories[start:start + BATCH_SIZE], pages, verify)
            outcomes.update(checked)
    for entry in retry["items"]:
        story = entry["story"]
        if story:
            if outcomes[story["id"]] == "retry":
                remaining.append(entry)
                continue
            if outcomes[story["id"]] == "unsupported":
                urls.extend(entry["urls"])
                continue
            if outcomes[story["id"]] != "ok":
                continue
            ready[story["id"]] = story
        else:
            # The analyst had no evidence yet. A reachable URL alone cannot validate a story.
            held = []
            selected = analyze_batch(mode, model, date, [entry["item"]], previous, window, held, pages)
            if held:
                remaining.extend(e for e in held if e["story"] or "item" in e)
                continue
            remember(previous, selected.values())
            ready.update(selected)
        urls.extend(entry["urls"])
    if not ready and not urls:
        if remaining:
            retry.update(items=remaining, checked=now)
        else:
            del state["page_retries"][key]
        save_state(state)
        return
    stories = {i: row for i, row in ready.items() if row["body"] not in retry["markdown"]}
    supplement = format_digest(mode, date, stories, bool(remaining)) if stories else ""
    chunks = TG_REPLY_MOD.split_chunks(TG_REPLY_MOD.clean_markdown_for_telegram(supplement))
    archive = issue_archive(mode, date, supplement, retry["markdown"])
    held = (dict(items=remaining, previous=list(previous.values()), window=retry["window"])
            if remaining else {})
    state["pending"] = dict(mode=mode, date=date, urls=urls, chunks=chunks, sent=0, markdown=archive,
                            held=held, supplement=key, chat_id=retry["chat_id"])
    save_state(state)
    finish_pending(state)


def finish_pending(state):
    pending = state["pending"]
    mode = pending["mode"]
    if pending["markdown"] and ((not pending["chunks"] and not pending.get("supplement"))
                                or not 0 <= pending["sent"] <= len(pending["chunks"])):
        raise ValueError("Invalid pending digest")
    if pending["sent"] < len(pending["chunks"]) or (pending.get("held") and "chat_id" not in pending):
        env = TG_REPLY_MOD.load_env(ENV_FILE)
        token = env.get("TELEGRAM_BOT_TOKEN")
        chat = env.get("TELEGRAM_CHAT_ID") or env.get("TELEGRAM_ALLOWED_USER_ID")
        if not token or not chat:
            raise ValueError("Missing Telegram settings")
        if "chat_id" not in pending:
            pending["chat_id"] = int(chat)
            save_state(state)
        if pending["chunks"]:
            deliver(pending, lambda: save_state(state), token, int(chat))
    if pending["markdown"]:
        filename = f'{mode}-{pending["date"]}.md'
        atomic_text(DIGESTS_DIR / filename, pending["markdown"] + "\n")
    now = datetime.now(timezone.utc)
    if pending["urls"]:
        path = STATE_DIR / "seen.json"
        seen = FETCH.load_seen(path)
        seen[mode].update(dict.fromkeys(pending["urls"], now.isoformat()))
        FETCH.save_seen(path, seen, now)
    # A weekly issue also covers today's news, as in the original scheduler.
    done = dict(state)
    incomplete = pending.get("held", {}).get("incomplete_collection")
    if not incomplete and not pending.get("supplement"):
        done.update({mode: now.isoformat(), "daily": now.isoformat()})
    retries = dict(state.get("page_retries", {}))
    key = pending.get("supplement")
    if key:
        retries.pop(key, None)
    if pending.get("held"):
        key = key or f"{mode}-{now.isoformat()}"
        retries[key] = dict(**pending["held"], mode=mode, date=pending["date"], markdown=pending["markdown"],
                            checked=now.isoformat(), chat_id=pending["chat_id"])
    if retries:
        done["page_retries"] = retries
    else:
        done.pop("page_retries", None)
    done.pop("pending")
    if incomplete:
        done["last_error"] = now.isoformat()
    else:
        done.pop("last_error", None)
    save_state(done)
    return not incomplete


def schedule(state, args):
    now = datetime.now(timezone.utc)
    daily = parse_iso(state.get("daily"))
    weekly = parse_iso(state.get("weekly"))
    error = parse_iso(state.get("last_error"))
    retry = [key for key, batch in state.get("page_retries", {}).items()
             if now - parse_iso(batch["checked"]) >= timedelta(minutes=args.backoff_minutes)]
    return dict(
        now=now.isoformat(), last_daily=state.get("daily"), last_weekly=state.get("weekly"),
        daily_due=daily is None or now - daily >= timedelta(hours=args.daily_hours),
        weekly_due=weekly is None or now - weekly >= timedelta(hours=args.weekly_hours),
        in_backoff=error is not None and now - error < timedelta(minutes=args.backoff_minutes),
        pending=state.get("pending", {}).get("mode"), retry=retry, model=args.model,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Auto catch-up runner for Vibecode Tech Radar.")
    parser.add_argument("--daily-hours", type=float, default=24.0)
    parser.add_argument("--weekly-hours", type=float, default=168.0)
    parser.add_argument("--backoff-minutes", type=float, default=60.0)
    parser.add_argument("--model", default="gemini-4-neon-high")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.dry_run:
        print(json.dumps(schedule(load_state(), args), ensure_ascii=False, indent=2))
        return 0
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with LOCK_FILE.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        state = load_state()
        due = schedule(state, args)
        if due["in_backoff"] or not (due["pending"] or due["weekly_due"] or due["daily_due"] or due["retry"]):
            return 0
        try:
            if "pending" not in state:
                # Check the earlier issue even if a new one became due during downtime.
                for key in due["retry"]:
                    retry_pages(state, key, due["now"], args.model)
                    state = load_state()
                if not due["weekly_due"] and not due["daily_due"]:
                    return 0
                mode = "weekly" if due["weekly_due"] else "daily"
                date = datetime.now().date().isoformat()
                held = {}
                exclude = {url for issue in state.get("page_retries", {}).values() if issue["mode"] == mode
                           for entry in issue["items"] for url in entry["urls"]}
                text, urls = make_digest(mode, args.model, date, deferred=held, exclude=exclude)
                chunks = TG_REPLY_MOD.split_chunks(TG_REPLY_MOD.clean_markdown_for_telegram(text))
                archive = issue_archive(mode, date, text) if text else ""
                state["pending"] = dict(mode=mode, date=date, markdown=archive, urls=urls,
                                        chunks=chunks, sent=0, held=held)
                save_state(state)
            if not finish_pending(state):
                return 1
        except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            state["last_error"] = datetime.now(timezone.utc).isoformat()
            save_state(state)
            print(f"Digest incomplete: {type(exc).__name__}", file=sys.stderr)
            return 1
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
