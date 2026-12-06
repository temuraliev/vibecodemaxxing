---
name: hype-check
description: Fact-check social videos (Instagram Reels, TikTok, YouTube Shorts), dropped .mp4 clips, or hype claims about AI/dev tools against primary sources and radar/profile.md. Use when the user shares a reel/TikTok/short link, video file, or asks 'правда или хайп / стоит ли добавить?'. Do NOT use for general coding, debugging, or UI builds.
---

# Hype Check (Video & Tool Fact-Checker)

Verify hype claims from short videos and social posts against primary sources, never taking influencer claims on faith.

## 1. Inspect Media Directly (Never Guess)
- **Local file attached/provided** (`.mp4`, `.mov`, `.webm`, image, audio): read it directly using `read_file` to watch visuals, read on-screen text, and hear the voiceover.
- **Video URL only** (Instagram, TikTok, YouTube Shorts, X): if `yt-dlp` is available, download once into `/tmp`:
  `yt-dlp --no-playlist -f "best[ext=mp4][filesize<45M]/best[filesize<45M]/best" --max-filesize 45M -o "/tmp/hype_%(id)s.%(ext)s" "<url>"`
  Inspect the downloaded file via `read_file`, then delete the `/tmp/hype_*` file.
- **Auth / Anti-bot block:** If a platform requires login, cookies, or shows a CAPTCHA/anti-bot check, STOP honestly and ask the user to forward the saved `.mp4` or screenshots — never bypass logins or bot gates.

## 2. Fact-Check Primary Sources (Evidence-First)
- Extract concrete tool names, GitHub repos, commands, benchmarks, and pricing claims from the clip.
- Verify live via `gh api`, official docs, and web search:
  - Does the repo/product actually exist and stay maintained? (real stars, recent commits, license)
  - Are there hidden catchpoints (paid subscription, enterprise-only, wrapper around a basic prompt, outdated 2024 trick)?

## 3. Compare With Our Setup
- Read `~/Documents/Vibecodemaxxing/radar/profile.md` and inspect `~/Documents/Vibecodemaxxing/plugins/vibecode-harness`.
- Check whether we already cover this capability natively (or better) to avoid duplicate tools and context bloat.

## 4. Crisp Russian Verdict
Keep the answer tight and scannable:
- **Фактчекинг:** `✅ Правда` / `⚠️ Полуправда` / `❌ Хайп / Кликбейт` — 1–3 factual sentences + verified primary URL(s).
- **Вердикт под тебя:** `🟢 Внедрить` / `🟡 На заметку` / `🔴 Пропустить`.
- **Зачем / Что даст:** concrete payoff for our stack (or exact reason to skip), plus 1 minimal next step only when `🟢`.
