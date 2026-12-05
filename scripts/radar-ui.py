#!/usr/bin/env python3
"""Local Web UI server for Vibecode Tech Radar (127.0.0.1 only, stdlib only)."""

import argparse
from datetime import datetime, timezone
import gzip
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse
import urllib.request
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parent.parent
UI_DIR = (REPO_ROOT / "radar" / "ui").resolve()
SOURCES_PATH = REPO_ROOT / "radar" / "sources.json"
DIGESTS_DIR = REPO_ROOT / "digests"
SEEN_PATH = REPO_ROOT / ".radar-state" / "seen.json"
FETCH_SCRIPT = REPO_ROOT / "scripts" / "radar-fetch.py"
SIDECARS_DIR = Path.home() / ".gemini" / "config" / "sidecars"

MAX_BODY_BYTES = 512 * 1024
USER_AGENT = "VibecodeRadar/1.0"
ALLOWED_CATEGORIES = {"ai_agents", "frontend_ts", "oss_community"}
ALLOWED_MODELS = {"pro", "flash", "flash_lite"}
AGENTAPI_FALLBACK = Path.home() / ".gemini" / "antigravity" / "bin" / "agentapi"


def find_agentapi_bin() -> Optional[str]:
    found = shutil.which("agentapi")
    if found:
        return found
    if AGENTAPI_FALLBACK.is_file():
        return str(AGENTAPI_FALLBACK)
    return None


def has_chat_bridge() -> bool:
    has_ls = bool(os.environ.get("ANTIGRAVITY_LS_ADDRESS") and os.environ.get("ANTIGRAVITY_CSRF_TOKEN"))
    return has_ls or (find_agentapi_bin() is not None)


def create_antigravity_chat(title: str, prompt: str, model: str = "pro") -> Dict[str, Any]:
    """Create a new Antigravity conversation via ConversationService or agentapi CLI."""
    clean_prompt = str(prompt or "").strip()[:12000]
    if not clean_prompt:
        return {"ok": False, "error": "Промпт не может быть пустым."}

    clean_title = re.sub(r"\s+", " ", str(title or "").strip())[:90] or "Задача из Vibecode Radar"
    clean_model = model if model in ALLOWED_MODELS else "pro"

    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    project_id = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()

    ls_error = ""
    if ls_addr and csrf:
        payload: Dict[str, Any] = {
            "title": clean_title,
            "model": clean_model,
            "tags": ["radar"],
            "prompt": [{"text": clean_prompt}],
        }
        if project_id:
            payload["projectId"] = project_id
        url = f"http://{ls_addr}/product.v1.ConversationService/CreateConversation"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": csrf,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                res_data = json.loads(resp.read().decode("utf-8"))
                conv_id = ((res_data.get("conversation") or {}).get("id")) or ""
                return {
                    "ok": True,
                    "method": "conversation_service",
                    "conversation_id": conv_id,
                    "title": clean_title,
                }
        except Exception as exc:
            ls_error = str(exc)

    agentapi_bin = find_agentapi_bin()
    if agentapi_bin:
        cmd = [
            agentapi_bin,
            "new-conversation",
            f"--model={clean_model}",
            f"--title={clean_title}",
            "--",
            clean_prompt,
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
            if res.returncode == 0:
                return {
                    "ok": True,
                    "method": "agentapi",
                    "conversation_id": "",
                    "title": clean_title,
                    "output": res.stdout.strip(),
                }
            cli_err = res.stderr.strip() or res.stdout.strip() or f"exit {res.returncode}"
            return {"ok": False, "error": f"{ls_error}; agentapi: {cli_err}".strip("; ")}
        except Exception as exc:
            return {"ok": False, "error": f"{ls_error}; agentapi: {exc}".strip("; ")}

    return {
        "ok": False,
        "error": ls_error or "Нет подключения к Antigravity (ни ConversationService, ни agentapi).",
    }


def local_tag(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def load_seen_safe() -> Dict[str, Dict[str, str]]:
    if not SEEN_PATH.exists():
        return {"daily": {}, "weekly": {}}
    try:
        data = json.loads(SEEN_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {
                "daily": dict(data.get("daily") or {}),
                "weekly": dict(data.get("weekly") or {}),
            }
    except (OSError, ValueError):
        pass
    return {"daily": {}, "weekly": {}}


def load_sources_normalized() -> Dict[str, Any]:
    data = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
    for feed in data.get("rss_feeds", []):
        feed["enabled"] = bool(feed.get("enabled", True))
    gh = data.get("github_trending") or {}
    for p in gh.get("trending_pages", []):
        p["enabled"] = bool(p.get("enabled", True))
    for q in gh.get("queries", []):
        q["enabled"] = bool(q.get("enabled", True))
    return data


def validate_sources_payload(data: Any) -> Tuple[bool, str]:
    if not isinstance(data, dict):
        return False, "Root payload must be a JSON object."
    feeds = data.get("rss_feeds")
    if not isinstance(feeds, list):
        return False, "`rss_feeds` must be a list."

    seen_ids = set()
    for idx, feed in enumerate(feeds):
        if not isinstance(feed, dict):
            return False, f"Feed #{idx} must be an object."
        fid = str(feed.get("id") or "").strip()
        name = str(feed.get("name") or "").strip()
        cat = str(feed.get("category") or "").strip()
        url = str(feed.get("url") or "").strip()
        if not fid or not name:
            return False, f"Feed #{idx} requires non-empty `id` and `name`."
        if fid in seen_ids:
            return False, f"Duplicate feed id: `{fid}`."
        seen_ids.add(fid)
        if cat not in ALLOWED_CATEGORIES:
            return False, f"Invalid category `{cat}` on feed `{fid}`."
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return False, f"Invalid http(s) URL on feed `{fid}`."
        max_items = feed.get("max_items", 10)
        if not isinstance(max_items, int) or max_items < 1 or max_items > 100:
            return False, f"Invalid `max_items` on feed `{fid}`."
        feed["enabled"] = bool(feed.get("enabled", True))

    gh = data.get("github_trending")
    if isinstance(gh, dict):
        queries = gh.get("queries", [])
        if not isinstance(queries, list):
            return False, "`github_trending.queries` must be a list."
        for idx, q in enumerate(queries):
            if not isinstance(q, dict) or not str(q.get("name") or "").strip() or not str(q.get("q") or "").strip():
                return False, f"GitHub query #{idx} requires `name` and `q`."
            q["enabled"] = bool(q.get("enabled", True))
    return True, ""


def list_digests() -> List[Dict[str, str]]:
    if not DIGESTS_DIR.exists():
        return []
    files = sorted(DIGESTS_DIR.glob("*.md"), key=lambda p: p.name, reverse=True)
    digests: List[Dict[str, str]] = []
    name_re = re.compile(r"^(daily|weekly)-(\d{4}-\d{2}-\d{2})\.md$")
    for path in files:
        try:
            content = path.read_text(encoding="utf-8")
        except OSError:
            continue
        match = name_re.match(path.name)
        if match:
            dtype, ddate = match.group(1), match.group(2)
        else:
            dtype = "other"
            ddate = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d")

        title = path.stem
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("# "):
                title = stripped[2:].strip()
                break
        digests.append(
            {
                "filename": path.name,
                "type": dtype,
                "date": ddate,
                "title": title,
                "content": content,
            }
        )
    return digests


def test_feed_url(url: str) -> Dict[str, Any]:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"ok": False, "error": "Разрешены только http:// и https:// URL."}

    req = urllib.request.Request(
        url.strip(),
        headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"},
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=8, context=ctx) as resp:
            raw = resp.read()
            encoding = (resp.headers.get("Content-Encoding") or "").lower()
            if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
        root = ET.fromstring(raw)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    root_name = local_tag(root.tag).lower()
    if root_name in ("rss", "rdf"):
        nodes = [el for el in root.iter() if local_tag(el.tag) == "item"]
        title_node = next((el for el in root.iter() if local_tag(el.tag) == "title"), None)
    elif root_name == "feed":
        nodes = [el for el in root.iter() if local_tag(el.tag) == "entry"]
        title_node = next((el for el in root if local_tag(el.tag) == "title"), None)
    else:
        return {"ok": False, "error": f"Непохоже на RSS или Atom (корневой тег: <{root_name}>)."}

    feed_title = (title_node.text or "").strip() if title_node is not None and title_node.text else ""
    sample_title = ""
    if nodes:
        for ch in nodes[0]:
            if local_tag(ch.tag) == "title" and ch.text:
                sample_title = ch.text.strip()
                break

    return {
        "ok": True,
        "feed_title": feed_title,
        "item_count": len(nodes),
        "sample_title": sample_title,
    }


def make_handler(port: int):
    class RadarUIHandler(BaseHTTPRequestHandler):
        server_version = "VibecodeRadarUI/1.0"

        def log_message(self, format: str, *args: Any) -> None:
            # Keep stdout quiet in daemon mode; stderr gets explicit errors only.
            pass

        def send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def read_json_body(self) -> Tuple[Optional[Any], Optional[str]]:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return None, "Invalid Content-Length."
            if length <= 0:
                return {}, None
            if length > MAX_BODY_BYTES:
                return None, "Payload too large."
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8")), None
            except (UnicodeDecodeError, ValueError) as exc:
                return None, f"Invalid JSON: {exc}"

        def serve_static(self, raw_path: str) -> None:
            rel = raw_path.lstrip("/") or "index.html"
            target = (UI_DIR / rel).resolve()
            if target != UI_DIR and UI_DIR not in target.parents:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(target))
            content_type = mime or "application/octet-stream"
            if content_type.startswith(("text/", "application/javascript")):
                content_type += "; charset=utf-8"
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/api/status":
                try:
                    sources = load_sources_normalized()
                    feeds = sources.get("rss_feeds", [])
                    active_feeds = sum(1 for f in feeds if f.get("enabled", True))
                    seen = load_seen_safe()
                    digests = list_digests()
                    self.send_json(
                        HTTPStatus.OK,
                        {
                            "active_feeds": active_feeds,
                            "total_feeds": len(feeds),
                            "digest_count": len(digests),
                            "seen_daily": len(seen["daily"]),
                            "seen_weekly": len(seen["weekly"]),
                            "port": port,
                            "chat_bridge": has_chat_bridge(),
                            "automations": {
                                "daily": (SIDECARS_DIR / "daily-tech-signal" / "sidecar.json").is_file(),
                                "weekly": (SIDECARS_DIR / "weekly-tech-deep-dive" / "sidecar.json").is_file(),
                            },
                        },
                    )
                except Exception as exc:
                    self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return

            if path == "/api/digests":
                self.send_json(HTTPStatus.OK, {"digests": list_digests()})
                return

            if path == "/api/sources":
                try:
                    self.send_json(HTTPStatus.OK, load_sources_normalized())
                except Exception as exc:
                    self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return

            self.serve_static(path)

        def do_PUT(self) -> None:
            path = urlparse(self.path).path
            if path != "/api/sources":
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                return

            body, err = self.read_json_body()
            if err:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": err})
                return

            ok, val_err = validate_sources_payload(body)
            if not ok:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": val_err})
                return

            try:
                SOURCES_PATH.parent.mkdir(parents=True, exist_ok=True)
                tmp = SOURCES_PATH.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                tmp.replace(SOURCES_PATH)
                self.send_json(HTTPStatus.OK, {"ok": True, "sources": load_sources_normalized()})
            except OSError as exc:
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            body, err = self.read_json_body()
            if err:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": err})
                return
            if not isinstance(body, dict):
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON object required."})
                return

            if path == "/api/sources/test":
                url = str(body.get("url") or "").strip()
                parsed = urlparse(url)
                if parsed.scheme not in ("http", "https") or not parsed.netloc:
                    self.send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "error": "URL должен начинаться с http:// или https://"},
                    )
                    return
                self.send_json(HTTPStatus.OK, test_feed_url(url))
                return

            if path == "/api/fetch":
                mode = str(body.get("mode") or "daily")
                if mode not in ("daily", "weekly"):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid mode."})
                    return
                dry_run = bool(body.get("dry_run", True))
                cmd = [sys.executable, str(FETCH_SCRIPT), "--mode", mode]
                if dry_run:
                    cmd.append("--dry-run")
                try:
                    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
                except subprocess.TimeoutExpired:
                    self.send_json(HTTPStatus.GATEWAY_TIMEOUT, {"error": "Fetch timed out (30s)."})
                    return
                if res.returncode != 0:
                    self.send_json(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        {"error": res.stderr.strip() or res.stdout.strip() or "Fetch failed."},
                    )
                    return
                try:
                    self.send_json(HTTPStatus.OK, json.loads(res.stdout))
                except ValueError as exc:
                    self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Invalid output: {exc}"})
                return

            if path == "/api/seen/reset":
                mode = str(body.get("mode") or "all")
                if mode not in ("daily", "weekly", "all"):
                    self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid reset mode."})
                    return
                seen = load_seen_safe()
                if mode in ("daily", "all"):
                    seen["daily"] = {}
                if mode in ("weekly", "all"):
                    seen["weekly"] = {}
                SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
                tmp = SEEN_PATH.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(seen, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(SEEN_PATH)
                self.send_json(HTTPStatus.OK, {"ok": True})
                return

            if path == "/api/send-to-chat":
                prompt = str(body.get("prompt") or "").strip()
                if not prompt:
                    self.send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Промпт не может быть пустым."})
                    return
                title = str(body.get("title") or "").strip()
                model = str(body.get("model") or "pro").strip()
                result = create_antigravity_chat(title=title, prompt=prompt, model=model)
                status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_GATEWAY
                self.send_json(status, result)
                return

            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    return RadarUIHandler


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Vibecode Tech Radar Web UI.")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()

    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.port))
    print(f"Vibecode Radar Web UI listening on http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
