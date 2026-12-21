"""Sends alerts to Telegram, Discord and Farcaster (through Neynar), whichever are set up, and keeps the
newest ones for the page's live feed. Prints every alert either way.

  TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID   a chat, group or @channel
  DISCORD_WEBHOOK_URL                     a channel's webhook
  NEYNAR_API_KEY + NEYNAR_SIGNER_UUID     cast on Farcaster (an approved signer made with that key)
  FARCASTER_CHANNEL                       optional: the channel id to cast in (for example "base")

Farcaster without both Neynar values runs as a dry run: the feed shows what it would have cast.
Shared by the Base agent starters (edit it in _kit/, not in a copy).
"""
from __future__ import annotations

import collections
import os
import threading
import time

import requests

FEED: collections.deque = collections.deque(maxlen=60)
_lock = threading.Lock()
FARCASTER_LIMIT = 320  # bytes in a standard cast


def send(text: str, buttons: list | None = None, cast: bool = True, kind: str = "alert") -> dict:
    """Send one alert everywhere that's set up. `buttons`: Telegram rows of {"text", "url"}."""
    print(text, flush=True)
    sent: list[str] = []
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if token and chat:
        body = {"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True}
        if buttons:
            body["reply_markup"] = {"inline_keyboard": buttons}
        if _post(f"https://api.telegram.org/bot{token}/sendMessage", body, {}, "Telegram"):
            sent.append("Telegram")
    hook = os.environ.get("DISCORD_WEBHOOK_URL")
    if hook and _post(hook, {"content": text[:1990]}, {}, "Discord"):
        sent.append("Discord")
    farcaster = None
    if cast:
        farcaster = cast_text(text)
        if farcaster.get("hash"):
            sent.append("Farcaster")
    item = {"at": time.time(), "text": text, "kind": kind, "sent": sent, "farcaster": farcaster}
    with _lock:
        FEED.appendleft(item)
    return item


def cast_text(text: str, embeds: list[str] | None = None, channel: str | None = None) -> dict:
    """Post a cast through Neynar, or describe the dry run when it isn't set up."""
    body = {"text": fit(text)}
    if embeds:
        body["embeds"] = [{"url": u} for u in embeds[:2]]
    ch = channel or os.environ.get("FARCASTER_CHANNEL") or None
    if ch:
        body["channel_id"] = ch
    key, signer = os.environ.get("NEYNAR_API_KEY"), os.environ.get("NEYNAR_SIGNER_UUID")
    if not (key and signer):
        return {"dryRun": True, "would": body}
    body["signer_uuid"] = signer
    try:
        r = requests.post("https://api.neynar.com/v2/farcaster/cast", json=body, headers={"x-api-key": key, "content-type": "application/json"}, timeout=15)
        j = r.json() if r.content else {}
    except (requests.RequestException, ValueError) as e:
        return {"error": f"{type(e).__name__}"}
    if r.status_code >= 300:
        return {"error": f"{r.status_code} {str(j.get('message', j))[:200]}"}
    return {"hash": (j.get("cast") or {}).get("hash"), "channel": ch}


def fit(text: str, limit: int = FARCASTER_LIMIT) -> str:
    """Trim to the cast limit in bytes, on a word boundary, with an ellipsis."""
    raw = text.encode()
    if len(raw) <= limit:
        return text
    cut = raw[: limit - 3].decode(errors="ignore")
    return (cut.rsplit(" ", 1)[0] if " " in cut else cut) + "…"


def configured() -> list[str]:
    out = []
    if os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
        out.append("Telegram")
    if os.environ.get("DISCORD_WEBHOOK_URL"):
        out.append("Discord")
    if os.environ.get("NEYNAR_API_KEY") and os.environ.get("NEYNAR_SIGNER_UUID"):
        out.append("Farcaster")
    return out


def feed(n: int = 12) -> list[dict]:
    with _lock:
        return list(FEED)[:n]


def _post(url: str, body: dict, headers: dict, where: str) -> bool:
    try:
        r = requests.post(url, json=body, headers=headers, timeout=10)
        if r.status_code >= 300:
            print(f"Couldn't send to {where}: {r.status_code} {r.text[:200]}", flush=True)
            return False
        return True
    except requests.RequestException as e:
        print(f"Couldn't send to {where}: {e}", flush=True)
        return False
