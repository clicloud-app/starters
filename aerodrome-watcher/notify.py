"""Sends alerts to Telegram and/or Discord, whichever is set up. Prints them either way."""
from __future__ import annotations

import os

import requests

# The chat connected from the page (telegram.py), when TELEGRAM_CHAT_ID isn't set.
CHAT: str | None = None


def chat() -> str | None:
    return (os.environ.get("TELEGRAM_CHAT_ID") or "").strip() or CHAT


def send(text: str, buttons: list | None = None) -> None:
    """`buttons`: Telegram rows of {"text", "url"} or {"text", "callback_data"} (Discord ignores them)."""
    print(text, flush=True)
    token, chat_id = os.environ.get("TELEGRAM_BOT_TOKEN"), chat()
    if token and chat_id:
        body = {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}
        if buttons:
            body["reply_markup"] = {"inline_keyboard": buttons}
        _post(f"https://api.telegram.org/bot{token}/sendMessage", body, "Telegram")
    hook = os.environ.get("DISCORD_WEBHOOK_URL")
    if hook:
        # Discord caps a message at 2,000 characters.
        _post(hook, {"content": text[:1990]}, "Discord")


def configured() -> list[str]:
    out = []
    if os.environ.get("TELEGRAM_BOT_TOKEN") and chat():
        out.append("Telegram")
    if os.environ.get("DISCORD_WEBHOOK_URL"):
        out.append("Discord")
    return out


def _post(url: str, body: dict, where: str) -> None:
    try:
        r = requests.post(url, json=body, timeout=10)
        if r.status_code >= 300:
            print(f"Couldn't send to {where}: {r.status_code} {r.text[:200]}", flush=True)
    except requests.RequestException as e:
        print(f"Couldn't send to {where}: {e}", flush=True)
