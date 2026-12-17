#!/usr/bin/env python3
"""Receive a Telegram request, verify a local draft and deliver a checkpointed reply."""

import argparse
import json
from pathlib import Path
import re
import ssl
import subprocess
import sys
import time
import tempfile
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse
import urllib.request

from radar_delivery import TG_REPLY_MOD, ask_agent, deliver, find_agentapi, find_bin, save_json
from radar_editor import format_fact_check, profile
from radar_evidence import question_parts, reviewer

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = Path.home() / ".config" / "vibecode-radar"
ENV_FILE = CONFIG_DIR / "telegram.env"
OFFSET_FILE = CONFIG_DIR / "offset.json"
YTDLP_FALLBACK = Path.home() / ".local" / "bin" / "yt-dlp"
MODEL_ID = "gemini-4-neon-high"

VIDEO_DOMAINS = (
    "instagram.com",
    "instagr.am",
    "tiktok.com",
    "vm.tiktok.com",
    "vt.tiktok.com",
    "youtube.com",
    "youtu.be",
    "x.com",
    "twitter.com",
)
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
AUTH_ERROR_MARKERS = (
    "login",
    "logged in",
    "sign in",
    "cookies",
    "private",
    "http error 403",
    "http error 401",
    "rate-limit",
    "rate limit",
    "challenge",
    "captcha",
)


def extract_urls(text: str) -> List[str]:
    return [u.rstrip(").,!?") for u in URL_RE.findall(text or "")]


def is_video_platform_url(url: str) -> bool:
    host = (urlparse(url).netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return any(host == d or host.endswith("." + d) for d in VIDEO_DOMAINS)


def is_auth_block_error(stderr_text: str) -> bool:
    low = (stderr_text or "").lower()
    return any(marker in low for marker in AUTH_ERROR_MARKERS)


def is_authorized_message(msg: Dict[str, Any], allowed_user_id: int) -> bool:
    frm = msg.get("from") or {}
    try:
        return int(frm.get("id")) == int(allowed_user_id)
    except (TypeError, ValueError):
        return False


def tg_get_updates(token: str, offset: Optional[int]) -> List[Dict[str, Any]]:
    ctx = ssl.create_default_context()
    q = "timeout=25" + (f"&offset={offset}" if offset is not None else "")
    url = f"https://api.telegram.org/bot{token}/getUpdates?{q}"
    with urllib.request.urlopen(urllib.request.Request(url), timeout=35, context=ctx) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not data.get("ok"):
        raise RuntimeError(data.get("description") or "getUpdates failed")
    return data.get("result") or []


def tg_download_file(token: str, file_id: str, dest_base: Path) -> Tuple[Optional[Path], str]:
    ctx = ssl.create_default_context()
    info_url = f"https://api.telegram.org/bot{token}/getFile?file_id={file_id}"
    with urllib.request.urlopen(urllib.request.Request(info_url), timeout=15, context=ctx) as resp:
        info = json.loads(resp.read().decode("utf-8"))
    if not info.get("ok"):
        return None, info.get("description") or "getFile failed"
    res = info["result"]
    size = int(res.get("file_size") or 0)
    if size > 20 * 1024 * 1024:
        return None, "Файл больше 20 МБ (лимит Telegram Bot API)."
    file_path = res.get("file_path") or ""
    ext = Path(file_path).suffix or ".mp4"
    local_path = dest_base.with_suffix(ext)
    dl_url = f"https://api.telegram.org/file/bot{token}/{file_path}"
    with urllib.request.urlopen(urllib.request.Request(dl_url), timeout=45, context=ctx) as dresp:
        local_path.write_bytes(dresp.read())
    return local_path, ""


def load_offset() -> Optional[int]:
    try:
        data = json.loads(OFFSET_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(data, dict) or type(data.get("offset")) is not int or data["offset"] < 0:
        raise ValueError("Invalid Telegram offset")
    return data["offset"]


def save_offset(offset: int) -> None:
    save_json(OFFSET_FILE, {"offset": offset})


def download_video_url(url: str, directory: Path) -> Tuple[Optional[Path], str]:
    ytdlp = find_bin("yt-dlp", YTDLP_FALLBACK)
    if not ytdlp:
        return None, "yt-dlp не установлен в ~/.local/bin/yt-dlp."
    out_tpl = str(directory / "media.%(ext)s")
    cmd = [
        ytdlp,
        "--no-playlist",
        "-f",
        "best[ext=mp4][filesize<45M]/best[filesize<45M]/best",
        "--max-filesize",
        "45M",
        "-o",
        out_tpl,
        url,
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=65, check=False)
    except subprocess.TimeoutExpired:
        return None, "Таймаут скачивания видео (65с)."
    if res.returncode != 0:
        return None, (res.stderr or res.stdout or "yt-dlp failed").strip()
    matches = sorted(p for p in directory.glob("media.*") if p.is_file() and p.suffix != ".part")
    return (matches[0], "") if matches else (None, "Файл после скачивания не найден.")


def build_agent_prompt(msg_id: int, text: str, local_media: Optional[Path]) -> str:
    media = (f"Открой и посмотри/прослушай файл {local_media} через read_file. "
             "Если содержимое недоступно, верни только MEDIA_UNAVAILABLE."
             if local_media else "Проверяй только переданный текст и доступные первоисточники.")
    instructions = (REPO_ROOT / "radar" / "hype-check.md").read_text(encoding="utf-8")
    return (
        f"Запрос на проверку №{msg_id}.\n{profile()}\n{instructions}\n{media}\n"
        f"Части запроса в JSON: {json.dumps(question_parts(text), ensure_ascii=False)}\n"
        f"Входные данные в JSON: {json.dumps(text, ensure_ascii=False)}"
    )


def media_id(msg):
    for key in ("video", "video_note"):
        if msg.get(key):
            return msg[key].get("file_id")
    doc = msg.get("document") or {}
    if (doc.get("mime_type") or "").lower().startswith(("video/", "image/")):
        return doc.get("file_id")
    if msg.get("photo"):
        return msg["photo"][-1].get("file_id")
    return None


def analyze(token, msg_id, text, file_id):
    agent = find_agentapi(find_bin)
    if not agent:
        return "⚠️ Сервис проверки недоступен. Проверь запуск Antigravity на devbox."
    with tempfile.TemporaryDirectory(prefix="tg_hype_") as folder:
        directory = Path(folder)
        media = None
        if file_id:
            media, reason = tg_download_file(token, file_id, directory / "media")
            if media is None:
                return "⚠️ Не удалось получить файл. Пришли видео до 20 МБ или скриншоты."
        else:
            video_url = next((url for url in extract_urls(text) if is_video_platform_url(url)), None)
            if video_url:
                media, reason = download_video_url(video_url, directory)
                if media is None:
                    why = ("Платформа ограничила доступ к ролику." if is_auth_block_error(reason)
                           else "Не удалось загрузить ролик.")
                    return f"⚠️ {why} Пришли видео файлом .mp4 или скриншотами."
        raw = ask_agent(directory, agent, MODEL_ID, f"TG Hype {msg_id}",
                        build_agent_prompt(msg_id, text, media))
        def shorten(prompt):
            folder = directory / "short"
            folder.mkdir(mode=0o700)
            return ask_agent(folder, agent, MODEL_ID, f"TG Hype {msg_id} · кратко", prompt)

        return format_fact_check(raw, revise=shorten, question=text,
                                 review=reviewer(agent, MODEL_ID, f"TG Hype {msg_id}", media))


def reply_path(msg):
    # Telegram message IDs are unique only inside their chat.
    source = int((msg.get("chat") or msg["from"])["id"])
    return CONFIG_DIR / f"reply-{source}-{int(msg['message_id'])}.json"


def process_message(token: str, chat_id: int, msg: Dict[str, Any]) -> None:
    msg_id = int(msg["message_id"])
    path = reply_path(msg)
    if path.exists():
        pending = json.loads(path.read_text(encoding="utf-8"))
    else:
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if text.startswith("/start"):
            answer = ("Пришли ссылку, текст, видео или скриншот. Отдельно проверю обещания и "
                      "объясню, где это пригодится. Можно добавить задачу, например "
                      "«Поможет быстрее сверять накладные?»")
        else:
            file_id = media_id(msg)
            if not (text or file_id):
                return
            TG_REPLY_MOD.send_telegram_message(
                token, chat_id, "⏳ Принял, проверяю…", reply_to=msg_id
            )
            try:
                answer = analyze(token, msg_id, text, file_id)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                print(f"Analysis failed: {type(exc).__name__}", file=sys.stderr, flush=True)
                answer = "⚠️ Не удалось завершить проверку. Пришли запрос ещё раз чуть позже."
        pending = {"chat_id": chat_id, "chunks": TG_REPLY_MOD.split_chunks(answer), "sent": 0}
        save_json(path, pending)

    deliver(pending, lambda: save_json(path, pending), token, chat_id, reply_to=msg_id)


def run_self_test() -> int:
    assert extract_urls("Посмотри https://www.instagram.com/reel/ABC123/ правда?") == [
        "https://www.instagram.com/reel/ABC123/"
    ]
    assert is_video_platform_url("https://www.instagram.com/reel/ABC/") is True
    assert is_video_platform_url("https://vt.tiktok.com/ZSxyz/") is True
    assert is_video_platform_url("https://youtube.com/shorts/abc") is True
    assert is_video_platform_url("https://github.com/VoltAgent/awesome-design-md") is False
    assert is_auth_block_error("ERROR: [Instagram] Sign in to confirm your age or cookies required") is True
    assert is_auth_block_error("network timed out") is False
    assert is_authorized_message({"from": {"id": 12345}}, 12345) is True
    assert is_authorized_message({"from": {"id": 99999}}, 12345) is False
    assert is_authorized_message({}, 12345) is False
    print("tg-hype-bot self-test: OK")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Personal Telegram Hype-Check Bot daemon.")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return run_self_test()

    warned_missing = False
    while True:
        env = TG_REPLY_MOD.load_env(ENV_FILE)
        token = env.get("TELEGRAM_BOT_TOKEN", "")
        allowed_raw = env.get("TELEGRAM_ALLOWED_USER_ID", "")
        chat_raw = env.get("TELEGRAM_CHAT_ID") or allowed_raw
        if not token or not allowed_raw:
            if not warned_missing:
                print(f"Waiting for {ENV_FILE}. Run scripts/tg-setup.py first.", flush=True)
                warned_missing = True
            time.sleep(30)
            continue

        warned_missing = False
        allowed_id = int(allowed_raw)
        chat_id = int(chat_raw)
        try:
            # Only a genuinely new installation can poll without an offset.
            offset = load_offset()
            updates = tg_get_updates(token, offset)
            for upd in updates:
                next_offset = int(upd["update_id"]) + 1
                if offset is not None and next_offset <= offset:
                    continue
                msg = upd.get("message")
                allowed = msg and is_authorized_message(msg, allowed_id)
                if allowed:
                    process_message(token, chat_id, msg)
                # A failed reply stops this batch. The next poll starts at that same update.
                save_offset(next_offset)
                offset = next_offset
                if allowed:
                    reply_path(msg).unlink(missing_ok=True)
        except Exception as exc:
            print(f"Polling or delivery failed: {type(exc).__name__}", file=sys.stderr, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    raise SystemExit(main())
