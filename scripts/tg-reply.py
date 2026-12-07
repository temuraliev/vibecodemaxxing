#!/usr/bin/env python3
"""Send plain UTF-8 replies back to the configured personal Telegram chat."""

import argparse
import json
from pathlib import Path
import re
import ssl
import sys
from typing import Dict, List, Optional
import urllib.request

DEFAULT_ENV_PATH = Path.home() / ".config" / "vibecode-radar" / "telegram.env"
CHUNK_LIMIT = 3900


def load_env(path: Path = DEFAULT_ENV_PATH) -> Dict[str, str]:
    env: Dict[str, str] = {}
    if not path.is_file():
        return env
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def split_chunks(text: str, limit: int = CHUNK_LIMIT) -> List[str]:
    cleaned = text.strip()
    if not cleaned:
        return []
    chunks: List[str] = []
    remaining = cleaned
    while len(remaining) > limit:
        cut = remaining.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = remaining.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


def send_telegram_message(
    token: str, chat_id: int, text: str, reply_to: Optional[int] = None
) -> None:
    ctx = ssl.create_default_context()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for idx, chunk in enumerate(split_chunks(text)):
        payload: Dict[str, object] = {
            "chat_id": chat_id,
            "text": chunk,
            "disable_web_page_preview": True,
        }
        if idx == 0 and reply_to:
            payload["reply_to_message_id"] = reply_to
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        if not res.get("ok"):
            raise RuntimeError(res.get("description") or "Telegram sendMessage failed")


def clean_markdown_for_telegram(md_text: str) -> str:
    """Convert Markdown digests into clean, readable plain UTF-8 text for Telegram."""
    out_lines: List[str] = []
    for raw_line in md_text.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            out_lines.append("")
            continue
        heading_match = re.match(r"^(#{1,4})\s+(.+)$", line.strip())
        if heading_match:
            if out_lines and out_lines[-1] != "":
                out_lines.append("")
            line = heading_match.group(2).strip()
        line = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r"\1 — \2", line)
        line = re.sub(r"`([^`]+)`", r"\1", line)
        line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
        out_lines.append(line)
    return "\n".join(out_lines).strip()


def run_self_test() -> int:
    sample = ("line " * 10 + "\n") * 120
    parts = split_chunks(sample, limit=300)
    assert len(parts) > 1
    assert all(len(p) <= 300 for p in parts)
    assert split_chunks("   ") == []
    cleaned = clean_markdown_for_telegram(
        "# Daily Tech Signal\n\n## 🤖 AI\n1. **[Tool](https://example.com)** `[🟢 Внедрить / попробовать]`\n   **Как применить:** `npx demo`"
    )
    assert "#" not in cleaned and "**" not in cleaned and "`" not in cleaned
    assert "Tool — https://example.com" in cleaned
    assert "[🟢 Внедрить / попробовать]" in cleaned
    assert "Как применить: npx demo" in cleaned
    print("tg-reply self-test: OK")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Send a message to the configured Telegram bot chat.")
    parser.add_argument("--text", type=str, default=None)
    parser.add_argument("--file", type=Path, default=None)
    parser.add_argument("--reply-to", type=int, default=None)
    parser.add_argument("--markdown-clean", action="store_true")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_PATH)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    text = args.text
    if args.file is not None:
        text = args.file.read_text(encoding="utf-8")
    if args.markdown_clean and text:
        text = clean_markdown_for_telegram(text)
    if not text or not text.strip():
        print("Error: --text or non-empty --file is required.", file=sys.stderr)
        return 1

    env = load_env(args.env_file)
    token = env.get("TELEGRAM_BOT_TOKEN", "")
    chat_raw = env.get("TELEGRAM_CHAT_ID") or env.get("TELEGRAM_ALLOWED_USER_ID") or ""
    if not token or not chat_raw:
        print(f"Error: Telegram config missing at {args.env_file}", file=sys.stderr)
        return 1

    send_telegram_message(token, int(chat_raw), text, reply_to=args.reply_to)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
