#!/usr/bin/env python3
"""Interactive one-time setup for personal Telegram Hype-Check Bot.
Stores TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_USER_ID in
~/.config/vibecode-radar/telegram.env with chmod 600 (never inside the repo).
"""

import getpass
import json
from pathlib import Path
import ssl
import time
import urllib.error
import urllib.request

CONFIG_DIR = Path.home() / ".config" / "vibecode-radar"
ENV_FILE = CONFIG_DIR / "telegram.env"


def tg_call(token: str, method: str, payload: dict = None, timeout: int = 15) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    ctx = ssl.create_default_context()
    if payload is not None:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
    else:
        req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not data.get("ok"):
        raise RuntimeError(data.get("description") or "Telegram API error")
    return data["result"]


def main() -> int:
    print("=== Настройка личного Telegram Hype-Check Bot ===")
    print("1. Открой @BotFather в Telegram -> /newbot -> скопируй токен.")
    token = getpass.getpass("Вставь Bot Token (ввод скрыт): ").strip()
    if not token or ":" not in token:
        print("Ошибка: некорректный формат токена.")
        return 1

    try:
        me = tg_call(token, "getMe")
    except Exception as exc:
        print(f"Не удалось проверить токен через Telegram API: {exc}")
        return 1

    bot_username = me.get("username", "")
    print(f"✅ Бот найден: @{bot_username}")

    # Flush old updates so we capture a fresh /start message
    offset = None
    try:
        old = tg_call(token, "getUpdates")
        if old:
            offset = old[-1]["update_id"] + 1
    except Exception:
        pass

    print(f"\n2. Теперь открой @{bot_username} в Telegram и нажми Start (или отправь любое сообщение).")
    print("Жду сообщение (до 90 секунд)...", flush=True)

    user_id = None
    chat_id = None
    deadline = time.time() + 90
    while time.time() < deadline:
        try:
            q = f"getUpdates?timeout=15" + (f"&offset={offset}" if offset is not None else "")
            updates = tg_call(token, q, timeout=20)
            for upd in updates:
                offset = upd["update_id"] + 1
                msg = upd.get("message")
                if not msg:
                    continue
                frm = msg.get("from") or {}
                chat = msg.get("chat") or {}
                if frm.get("id") and chat.get("id"):
                    user_id = int(frm["id"])
                    chat_id = int(chat["id"])
                    break
            if user_id is not None:
                break
        except urllib.error.URLError:
            time.sleep(2)
        except Exception:
            time.sleep(2)

    if user_id is None or chat_id is None:
        print("Таймаут ожидания сообщения. Запусти скрипт ещё раз и нажми /start в боте.")
        return 1

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    ENV_FILE.write_text(
        f"TELEGRAM_BOT_TOKEN={token}\n"
        f"TELEGRAM_ALLOWED_USER_ID={user_id}\n"
        f"TELEGRAM_CHAT_ID={chat_id}\n",
        encoding="utf-8",
    )
    ENV_FILE.chmod(0o600)

    try:
        tg_call(
            token,
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": "✅ Бот подключён! Теперь просто кидай сюда ссылки из Instagram/TikTok/Shorts или видео .mp4 — проверю правдивость и полезность под твой стек.",
                "disable_web_page_preview": True,
            },
        )
    except Exception as exc:
        print(f"Конфиг сохранён, но тестовое сообщение не ушло: {exc}")

    print(f"\n✅ Готово! Конфиг сохранён с правами 600 в {ENV_FILE}")
    print(f"Привязан только твой Telegram User ID: {user_id}")
    print("Теперь включи 'Telegram Hype-Check Bot' в панели Automations Antigravity.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
