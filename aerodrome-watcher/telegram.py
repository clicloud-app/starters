"""Telegram: connect with a link instead of a chat id, and answer commands.

With only TELEGRAM_BOT_TOKEN set, the scout's page shows a "Connect Telegram" link
(t.me/<your bot>?start=<code>). Opening it and pressing Start sends the bot that code, and the chat it
came from becomes where alerts go. The code changes after each use, so an old link can't take over.
With TELEGRAM_CHAT_ID set (a channel, say), that chat is used and the link isn't shown.

Commands, from the connected chat only:
  /status            positions right now
  /pools             the best pools right now
  /watch 0x…         start watching a wallet
  /unwatch 0x…       stop watching it
  /test              send a test alert
  /disconnect        stop sending alerts here (the page shows a new link)
  /mute              no alerts for an hour (/mute 3 for three hours); /unmute

Alerts about a position come with buttons: open the pool on Aerodrome, status, mute for an hour.
"""
from __future__ import annotations

import os
import secrets
import threading
import time

import requests

API = "https://api.telegram.org/bot{token}/{method}"
HELP = (
    "Commands:\n/status: positions right now\n/pools: the best pools right now\n/watch 0x…: watch a wallet\n"
    "/unwatch 0x…: stop watching it\n/test: send a test alert\n/mute: no alerts for an hour (/mute 3: three hours)\n/unmute\n/disconnect: stop alerts here"
)


def token() -> str | None:
    return (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip() or None


def fixed_chat() -> str | None:
    return (os.environ.get("TELEGRAM_CHAT_ID") or "").strip() or None


def call(method: str, **params):
    t = token()
    if not t:
        return None
    r = requests.post(API.format(token=t, method=method), json=params, timeout=params.get("timeout", 0) + 15)
    body = r.json()
    if not body.get("ok"):
        raise RuntimeError(body.get("description") or f"Telegram said {r.status_code}")
    return body["result"]


class Bot:
    """Pairing and commands. `state` is a dict the app saves with the rest of its state; `handlers`
    maps command names to functions that take the argument text and return the reply."""

    def __init__(self, state: dict, save, handlers: dict) -> None:
        self.state, self.save, self.handlers = state, save, handlers
        self.username: str | None = None
        self.error: str | None = None
        if not self.state.get("code"):
            self.state["code"] = secrets.token_urlsafe(9)

    @property
    def chat(self) -> str | None:
        return fixed_chat() or self.state.get("chat")

    def connect_link(self) -> str | None:
        """The link the page shows, or None once a chat is connected (or there's no bot)."""
        if not token() or self.chat or not self.username:
            return None
        return f"https://t.me/{self.username}?start={self.state['code']}"

    def _allowed(self, chat: dict) -> bool:
        want = self.chat
        if not want:
            return False
        return want in (str(chat.get("id")), f"@{chat.get('username')}" if chat.get("username") else "")

    def handle(self, update: dict) -> tuple[str, str] | None:
        """One update in, (chat id, reply) out. Kept free of network calls so it's easy to test."""
        msg = update.get("message") or update.get("channel_post") or {}
        text, chat = (msg.get("text") or "").strip(), msg.get("chat") or {}
        if not text.startswith("/") or not chat:
            return None
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@", 1)[0].lower()
        chat_id = str(chat.get("id"))
        if cmd == "/start":
            if self._allowed(chat):
                return chat_id, "Already connected. " + HELP
            if fixed_chat() or self.state.get("chat"):
                return chat_id, "This scout already sends its alerts to another chat."
            if arg.strip() != self.state.get("code"):
                return chat_id, "Open the Connect Telegram link on the scout's page to connect this chat."
            self.state.update(chat=chat_id, code=secrets.token_urlsafe(9), connected_at=time.time())
            self.save()
            first = self.handlers.get("status", lambda _a: "")("")
            return chat_id, "Connected: alerts from this scout come here now.\n\n" + first + "\n\n" + HELP
        if not self._allowed(chat):
            return None  # strangers get no answer at all
        if cmd == "/disconnect":
            if fixed_chat():
                return chat_id, "This chat is set in TELEGRAM_CHAT_ID; change it there to stop."
            self.state.pop("chat", None)
            self.state["code"] = secrets.token_urlsafe(9)
            self.save()
            return chat_id, "Disconnected. Alerts stop here; the scout's page shows a new Connect link."
        name = cmd.lstrip("/")
        if name in self.handlers:
            try:
                return chat_id, self.handlers[name](arg.strip())
            except Exception as e:  # noqa: BLE001 - say what went wrong instead of going quiet
                return chat_id, f"That didn't work: {e}"
        return chat_id, HELP

    def callback(self, update: dict) -> tuple[str, str, str] | None:
        """A button press under an alert: (callback id, chat id, reply). Same chat rule as commands."""
        q = update.get("callback_query") or {}
        chat = (q.get("message") or {}).get("chat") or {}
        if not q or not self._allowed(chat):
            return None
        name = (q.get("data") or "").split(":", 1)[0]
        fn = self.handlers.get(name)
        return (q["id"], str(chat.get("id")), fn("") if fn else HELP) if fn else (q["id"], str(chat.get("id")), HELP)

    def run(self) -> None:
        """Long-polls Telegram for messages; runs in its own thread."""
        try:
            self.username = call("getMe")["username"]
        except Exception as e:  # noqa: BLE001
            self.error = f"Couldn't reach the Telegram bot: {e}"
            print(self.error, flush=True)
            return
        offset = self.state.get("offset", 0)
        while True:
            try:
                updates = call("getUpdates", offset=offset, timeout=30, allowed_updates=["message", "channel_post", "callback_query"])
                self.error = None
            except Exception as e:  # noqa: BLE001
                self.error = f"Telegram: {e}"
                time.sleep(10)
                continue
            for u in updates or []:
                offset = max(offset, u["update_id"] + 1)
                if "callback_query" in u:
                    cb = self.callback(u)
                    try:
                        call("answerCallbackQuery", callback_query_id=u["callback_query"]["id"])
                        if cb:
                            call("sendMessage", chat_id=cb[1], text=cb[2][:4000], disable_web_page_preview=True)
                    except Exception as e:  # noqa: BLE001
                        print(f"Couldn't answer a button on Telegram: {e}", flush=True)
                    continue
                out = self.handle(u)
                if out:
                    try:
                        call("sendMessage", chat_id=out[0], text=out[1][:4000], disable_web_page_preview=True)
                    except Exception as e:  # noqa: BLE001
                        print(f"Couldn't reply on Telegram: {e}", flush=True)
            if updates:
                self.state["offset"] = offset
                self.save()

    def start(self) -> None:
        if token():
            threading.Thread(target=self.run, daemon=True).start()
