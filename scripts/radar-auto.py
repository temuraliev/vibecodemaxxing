#!/usr/bin/env python3
"""Auto catch-up runner for Vibecode Tech Radar.
Checks age of the latest daily (>=24h) and weekly (>=7d) digests and launches
a new Antigravity conversation via agentapi only when due (0 tokens otherwise).
"""

import argparse
from datetime import datetime, timedelta, timezone
import fcntl
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Dict, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
DIGESTS_DIR = REPO_ROOT / "digests"
STATE_DIR = REPO_ROOT / ".radar-state"
STATE_FILE = STATE_DIR / "last-runs.json"
LOCK_FILE = STATE_DIR / "auto.lock"
AGENTAPI_FALLBACK = Path.home() / ".gemini" / "antigravity" / "bin" / "agentapi"

DAILY_PROMPT = (
    f"Read `{REPO_ROOT}/radar/profile.md` first, then run "
    f"`python3 {REPO_ROOT}/scripts/radar-fetch.py --mode daily`. "
    "Apply strict zero-noise editorial filtering: HARD REJECT enterprise cloud / GCP / Vertex AI / "
    "Gemini Enterprise posts, corporate PR / policy / funding / legal news, minor SaaS changelog tweaks, "
    "pure academic theory without practical dev impact, podcast/newsletter meta-posts, and novelty demos/toys. "
    "Score remaining unique items 1-10 against `profile.md`, keeping ONLY items scoring 8-10/10 "
    "(merge duplicates across sources, keeping the official/primary URL). ZERO-PADDING RULE: include strictly "
    "0 to 5 items MAX — never pad to hit a quota. If 0 items qualify (or `new_count == 0`), reply in Russian "
    "with 2 lines ('Сегодня без критичных обновлений — проверенные источники без важного сигнала.') and stop "
    "WITHOUT writing a filler digest file and WITHOUT messaging Telegram. For each qualifying item: attach ONE verdict badge right next to the "
    "link title: `[🟢 Внедрить / попробовать]`, `[🟡 Взять на заметку]`, or `[⚪ Для кругозора]`. Write 1-2 crisp "
    "sentences explaining what changed, and for every 🟢 and 🟡 item add two short lines right below: "
    "`**Как применить:** ...` and `**Что даст:** ...`. Group by `🤖 AI, Агенты & Antigravity`, "
    "`⚛️ TS / Next.js / Frontend`, `🔥 Топ GitHub & Инструменты` (omit empty groups). Save to "
    f"`{REPO_ROOT}/digests/daily-YYYY-MM-DD.md` using today's date, then deliver it to Telegram via "
    f"`python3 {REPO_ROOT}/scripts/tg-reply.py --markdown-clean --file {REPO_ROOT}/digests/daily-YYYY-MM-DD.md`, "
    "and present the same summary in chat."
)

WEEKLY_PROMPT = (
    f"Read `{REPO_ROOT}/radar/profile.md` and inspect "
    f"`{REPO_ROOT}/plugins/vibecode-harness` (skills, agents, hooks) to know our exact stack and "
    f"active setup. Then run `python3 {REPO_ROOT}/scripts/radar-fetch.py --mode weekly`. "
    "Apply strict anti-noise filtering: HARD REJECT enterprise cloud / GCP / Vertex AI / Gemini Enterprise posts, "
    "corporate PR / funding / policy news, minor SaaS changelog tweaks, podcast/newsletter meta-posts, and "
    "novelty toys without practical workflow value. Merge duplicates across sources (keeping primary URLs) and "
    "select strictly the top 5-10 highest-impact practical developments of the week against `profile.md`. "
    "For every selected item, attach ONE verdict badge right next to the link title: "
    "`[🟢 Внедрить / попробовать]`, `[🟡 Взять на заметку]`, or `[⚪ Для кругозора]`, write 1-2 sentences on what "
    "changed, and for every 🟢 and 🟡 item add two concrete lines right below: `**Как применить:** ...` and "
    "`**Что даст:** ...`. Group into `🧠 Главные сдвиги недели (AI, Агенты, Antigravity & MCP)`, "
    "`⚛️ Фронтенд и TypeScript / Next.js`, `🛠️ Новые GitHub-репо, скиллы и инструменты`, plus a prioritized "
    "`⚡ Что реально стоит обновить в vibecode-harness` section sorted by effort/payoff (only real justified "
    "upgrades; state 'Обновления не требуются' if none). Save the report to "
    f"`{REPO_ROOT}/digests/weekly-YYYY-MM-DD.md` using today's date, then deliver it to Telegram via "
    f"`python3 {REPO_ROOT}/scripts/tg-reply.py --markdown-clean --file {REPO_ROOT}/digests/weekly-YYYY-MM-DD.md`, "
    "and present it clearly in chat."
)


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


def load_state() -> Dict[str, str]:
    if not STATE_FILE.exists():
        return {}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return dict(data) if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: Dict[str, str]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE_FILE)


def latest_digest_mtime(prefix: str) -> Optional[datetime]:
    if not DIGESTS_DIR.exists():
        return None
    mtimes = []
    for path in DIGESTS_DIR.glob(f"{prefix}-*.md"):
        try:
            mtimes.append(datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc))
        except OSError:
            continue
    return max(mtimes) if mtimes else None


def newer_dt(a: Optional[datetime], b: Optional[datetime]) -> Optional[datetime]:
    if a and b:
        return a if a >= b else b
    return a or b


def find_agentapi() -> Optional[str]:
    found = shutil.which("agentapi")
    if found:
        return found
    if AGENTAPI_FALLBACK.is_file():
        return str(AGENTAPI_FALLBACK)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Auto catch-up runner for Vibecode Tech Radar.")
    parser.add_argument("--daily-hours", type=float, default=24.0)
    parser.add_argument("--weekly-hours", type=float, default=168.0)
    parser.add_argument("--backoff-minutes", type=float, default=60.0)
    parser.add_argument("--model", type=str, default="gemini-4-neon-high")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock_fh = LOCK_FILE.open("w", encoding="utf-8")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        if args.dry_run:
            print(json.dumps({"locked": True, "action": "skip"}))
        return 0

    try:
        now = datetime.now(timezone.utc)
        state = load_state()

        last_daily = newer_dt(parse_iso(state.get("daily")), latest_digest_mtime("daily"))
        last_weekly = newer_dt(parse_iso(state.get("weekly")), latest_digest_mtime("weekly"))
        last_error = parse_iso(state.get("last_error"))

        daily_due = (last_daily is None) or ((now - last_daily) >= timedelta(hours=args.daily_hours))
        weekly_due = (last_weekly is None) or ((now - last_weekly) >= timedelta(hours=args.weekly_hours))
        in_backoff = (last_error is not None) and ((now - last_error) < timedelta(minutes=args.backoff_minutes))

        if args.dry_run:
            print(
                json.dumps(
                    {
                        "now": now.isoformat(),
                        "last_daily": last_daily.isoformat() if last_daily else None,
                        "last_weekly": last_weekly.isoformat() if last_weekly else None,
                        "daily_due": daily_due,
                        "weekly_due": weekly_due,
                        "in_backoff": in_backoff,
                        "model": args.model,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if in_backoff or (not weekly_due and not daily_due):
            return 0

        agentapi_bin = find_agentapi()
        if not agentapi_bin:
            state["last_error"] = now.isoformat()
            save_state(state)
            print("agentapi binary not found.", file=sys.stderr)
            return 1

        if weekly_due:
            title, prompt, mode = "Weekly Tech Deep Dive", WEEKLY_PROMPT, "weekly"
        else:
            title, prompt, mode = "Daily Tech Signal", DAILY_PROMPT, "daily"

        res = subprocess.run(
            [agentapi_bin, "new-conversation", f"--model={args.model}", f"--title={title}", "--", prompt],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if res.returncode != 0:
            state["last_error"] = now.isoformat()
            save_state(state)
            print(res.stderr.strip() or res.stdout.strip() or f"agentapi exited {res.returncode}", file=sys.stderr)
            return 1

        now_iso = now.isoformat()
        state["daily"] = now_iso
        if mode == "weekly":
            state["weekly"] = now_iso
        state.pop("last_error", None)
        save_state(state)
        return 0
    finally:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        lock_fh.close()


if __name__ == "__main__":
    raise SystemExit(main())
