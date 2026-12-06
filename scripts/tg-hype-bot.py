#!/usr/bin/env python3
"""Personal Telegram Hype-Check Bot daemon.
Long-polls Telegram Bot API, downloads shared Reels/TikTok/Shorts via yt-dlp
(or receives forwarded .mp4 files directly), and dispatches a Gemini 4 Neon
fact-check turn via agentapi that replies back to Telegram.
"""

import argparse
import json
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse
import urllib.request

from importlib.machinery import SourceFileLoader

REPO_ROOT = Path(__file__).resolve().parent.parent
TG_REPLY_MOD = SourceFileLoader("tg_reply", str(REPO_ROOT / "scripts" / "tg-reply.py")).load_module()

CONFIG_DIR = Path.home() / ".config" / "vibecode-radar"
ENV_FILE = CONFIG_DIR / "telegram.env"
OFFSET_FILE = CONFIG_DIR / "offset.json"
YTDLP_FALLBACK = Path.home() / ".local" / "bin" / "yt-dlp"
AGENTAPI_FALLBACK = Path.home() / ".gemini" / "antigravity" / "bin" / "agentapi"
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


def find_bin(name: str, fallback: Path) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    if fallback.is_file():
        return str(fallback)
    return None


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
    if not OFFSET_FILE.is_file():
        return None
    try:
        data = json.loads(OFFSET_FILE.read_text(encoding="utf-8"))
        val = data.get("offset")
        return int(val) if val is not None else None
    except (OSError, ValueError, TypeError):
        return None


def save_offset(offset: int) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = OFFSET_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"offset": offset}), encoding="utf-8")
    tmp.replace(OFFSET_FILE)


def download_video_url(url: str, msg_id: int) -> Tuple[Optional[Path], str]:
    ytdlp = find_bin("yt-dlp", YTDLP_FALLBACK)
    if not ytdlp:
        return None, "yt-dlp не установлен в ~/.local/bin/yt-dlp."
    for old in Path("/tmp").glob(f"tg_hype_{msg_id}.*"):
        old.unlink(missing_ok=True)
    out_tpl = f"/tmp/tg_hype_{msg_id}.%(ext)s"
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
    matches = sorted(Path("/tmp").glob(f"tg_hype_{msg_id}.*"))
    return (matches[0], "") if matches else (None, "Файл после скачивания не найден.")


def build_agent_prompt(msg_id: int, text: str, local_media: Optional[Path]) -> str:
    reply_file = f"/tmp/tg_hype_{msg_id}_reply.txt"
    media_block = (
        f"- Локальный скачанный медиафайл: `{local_media}` — сначала открой и посмотри/прослушай его через `read_file`."
        if local_media
        else "- Локального медиафайла нет; опирайся на текст/URL ниже и проверь первоисточники."
    )
    return (
        f"Запрос с телефона из Telegram (message_id={msg_id}).\n"
        f"1. Прочитай и строго следуй скиллу `~/Documents/Vibecodemaxxing/plugins/vibecode-harness/skills/hype-check/SKILL.md` "
        f"и профилю `~/Documents/Vibecodemaxxing/radar/profile.md`.\n"
        f"2. Входные данные:\n"
        f"- Текст/ссылка: {text or '(без текста)'}\n"
        f"{media_block}\n"
        f"3. Проверь заявления ролика вживую (GitHub API через `gh api`, официальные доки, web search) и сверь с `~/Documents/Vibecodemaxxing/plugins/vibecode-harness`.\n"
        f"4. Сформируй короткий, честный ответ на русском (до ~2200 символов, чистый текст без лишней Markdown-разметки, с прямыми URL первоисточников):\n"
        f"   - Фактчекинг: ✅ Правда / ⚠️ Полуправда / ❌ Хайп — что реально за этим стоит\n"
        f"   - Вердикт под тебя: 🟢 Внедрить / 🟡 На заметку / 🔴 Пропустить\n"
        f"   - Зачем / Что даст: конкретная польза (или почему пропустить) + 1 следующий шаг, если 🟢.\n"
        f"5. Сохрани готовый текст ответа в `{reply_file}` и отправь его пользователю командой:\n"
        f"   `python3 ~/Documents/Vibecodemaxxing/scripts/tg-reply.py --reply-to {msg_id} --file {reply_file}`\n"
        f"6. После успешной отправки удали временные файлы: `rm -f /tmp/tg_hype_{msg_id}*`."
    )


def process_message(token: str, chat_id: int, msg: Dict[str, Any]) -> None:
    msg_id = int(msg["message_id"])
    text = (msg.get("text") or msg.get("caption") or "").strip()
    if text.startswith("/start"):
        TG_REPLY_MOD.send_telegram_message(
            token,
            chat_id,
            "Готов! Кидай ссылку из Instagram / TikTok / YouTube Shorts или сам файл .mp4.",
            reply_to=msg_id,
        )
        return

    local_media: Optional[Path] = None
    dest_base = Path(f"/tmp/tg_hype_{msg_id}")

    # 1. Check direct uploaded video / video_note / document / photo
    file_id = None
    if msg.get("video"):
        file_id = msg["video"].get("file_id")
    elif msg.get("video_note"):
        file_id = msg["video_note"].get("file_id")
    elif msg.get("document"):
        mime = (msg["document"].get("mime_type") or "").lower()
        if mime.startswith(("video/", "image/")):
            file_id = msg["document"].get("file_id")
    elif msg.get("photo"):
        file_id = msg["photo"][-1].get("file_id")

    if file_id:
        TG_REPLY_MOD.send_telegram_message(token, chat_id, "⏳ Принял файл, передаю на проверку…", reply_to=msg_id)
        local_media, dl_err = tg_download_file(token, file_id, dest_base)
        if dl_err:
            TG_REPLY_MOD.send_telegram_message(token, chat_id, f"⚠️ Не смог скачать файл из Telegram: {dl_err}", reply_to=msg_id)
            return
    else:
        urls = extract_urls(text)
        video_url = next((u for u in urls if is_video_platform_url(u)), None)
        if video_url:
            TG_REPLY_MOD.send_telegram_message(token, chat_id, "⏳ Принял ссылку, скачиваю и проверяю…", reply_to=msg_id)
            local_media, yt_err = download_video_url(video_url, msg_id)
            if local_media is None:
                if is_auth_block_error(yt_err):
                    TG_REPLY_MOD.send_telegram_message(
                        token,
                        chat_id,
                        "⚠️ Платформа закрыла ролик логином/ограничением — я не обхожу логины. "
                        "Сохрани видео на телефон и скинь сюда файлом .mp4 (или скрином), сразу разберу!",
                        reply_to=msg_id,
                    )
                    return
                # Non-auth yt-dlp failure: fall back to checking URL text/title if possible
        elif text:
            TG_REPLY_MOD.send_telegram_message(token, chat_id, "⏳ Проверяю первоисточники…", reply_to=msg_id)
        else:
            return

    agentapi_bin = find_bin("agentapi", AGENTAPI_FALLBACK)
    if not agentapi_bin:
        TG_REPLY_MOD.send_telegram_message(token, chat_id, "⚠️ Не найден бинарник agentapi на Mac.", reply_to=msg_id)
        return

    prompt = build_agent_prompt(msg_id, text, local_media)
    title_hint = (text[:45] + "…") if len(text) > 45 else (text or "Видео из Telegram")
    res = subprocess.run(
        [agentapi_bin, "new-conversation", f"--model={MODEL_ID}", f"--title=TG Hype: {title_hint}", "--", prompt],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if res.returncode != 0:
        err_msg = (res.stderr or res.stdout or f"exit {res.returncode}").strip()[:300]
        TG_REPLY_MOD.send_telegram_message(token, chat_id, f"⚠️ Не удалось запустить агента: {err_msg}", reply_to=msg_id)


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
        offset = load_offset()
        try:
            updates = tg_get_updates(token, offset)
            for upd in updates:
                next_offset = int(upd["update_id"]) + 1
                save_offset(next_offset)
                msg = upd.get("message")
                if not msg:
                    continue
                if not is_authorized_message(msg, allowed_id):
                    continue
                try:
                    process_message(token, chat_id, msg)
                except Exception as exc:
                    print(f"Error handling message {msg.get('message_id')}: {exc}", file=sys.stderr, flush=True)
        except Exception as exc:
            print(f"Polling error: {exc}", file=sys.stderr, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    raise SystemExit(main())
