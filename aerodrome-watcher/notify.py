"""Sends alerts to Telegram and/or Discord, whichever is set up. Prints them either way."""
from __future__ import annotations

import os

import requests


def send(text: str) -> None:
    print(text, flush=True)
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if token and chat:
        _post(f"https://api.telegram.org/bot{token}/sendMessage", {"chat_id": chat, "text": text, "disable_web_page_preview": True}, "Telegram")
    hook = os.environ.get("DISCORD_WEBHOOK_URL")
    if hook:
        # Discord caps a message at 2,000 characters.
        _post(hook, {"content": text[:1990]}, "Discord")


def configured() -> list[str]:
    out = []
    if os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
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
