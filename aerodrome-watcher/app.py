"""Aerodrome position watcher: looks at the watched wallets every few minutes, alerts when something
changes, sends a daily summary, and serves a status page. Read-only: it never holds a key.

Settings (environment variables):
  WALLETS               comma-separated Base addresses to watch (required)
  SUGAR_RPC_URI_8453    a Base RPC URL (recommended: the public one is rate-limited)
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID   send alerts to Telegram
  DISCORD_WEBHOOK_URL   send alerts to Discord
  CHECK_EVERY_MINUTES   how often to look (default 10)
  SUMMARY_HOUR_UTC      hour of the daily summary, 0-23 (default 13); "off" for none
  EMISSIONS_ALERT_USD   alert when a position's unclaimed emissions pass this much (optional)
  PAGE_KEY              if set, the status page and /api/positions need ?key=<this> (optional)
"""
from __future__ import annotations

import asyncio
import html
import json
import os
import re
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import notify
from watcher import changes, short, summary, usd

ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")


def wallets() -> list[str]:
    ws = [w.strip() for w in os.environ.get("WALLETS", "").split(",") if w.strip()]
    bad = [w for w in ws if not ADDRESS.match(w)]
    if bad:
        raise SystemExit(f"These aren't Base addresses: {', '.join(bad)}. WALLETS takes 0x… addresses, separated by commas.")
    return ws


def state_path() -> Path:
    if os.environ.get("STATE_PATH"):
        return Path(os.environ["STATE_PATH"])
    return Path("/data/state.json") if Path("/data").is_dir() else Path("state.json")


class Watch:
    def __init__(self) -> None:
        self.wallets = wallets()
        self.every = max(1.0, float(os.environ.get("CHECK_EVERY_MINUTES", "10")))
        hour = os.environ.get("SUMMARY_HOUR_UTC", "13").strip().lower()
        self.summary_hour = None if hour in ("off", "none", "") else int(hour) % 24
        threshold = os.environ.get("EMISSIONS_ALERT_USD", "").strip()
        self.emissions_alert = float(threshold) if threshold else None
        self.lock = threading.Lock()
        self.now: dict = {}
        self.checked_at: float | None = None
        self.error: str | None = None
        self.summary_day: str | None = None
        self.load()

    def load(self) -> None:
        try:
            s = json.loads(state_path().read_text())
            self.now, self.checked_at, self.summary_day = s.get("now", {}), s.get("checked_at"), s.get("summary_day")
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        try:
            state_path().write_text(json.dumps({"now": self.now, "checked_at": self.checked_at, "summary_day": self.summary_day}))
        except OSError as e:
            print(f"Couldn't save state: {e}", flush=True)

    def look(self, read=None) -> None:
        """One check. `read` is chain.read, swapped out in tests."""
        if read is None:
            from chain import read as chain_read

            read = chain_read
        try:
            now = asyncio.run(read(self.wallets))
        except Exception as e:  # noqa: BLE001 - keep watching; the page and logs show what went wrong
            self.error = f"{type(e).__name__}: {e}"
            print(f"Couldn't read positions: {self.error}", flush=True)
            traceback.print_exc()
            return
        with self.lock:
            prev, first = self.now, self.checked_at is None
            self.now, self.checked_at, self.error = now, time.time(), None
        if first:
            notify.send(f"Watching {len(now)} Aerodrome position{'s' if len(now) != 1 else ''} across {len(self.wallets)} wallet{'s' if len(self.wallets) != 1 else ''}.")
        for msg in changes(prev, now, self.emissions_alert):
            notify.send(msg)
        day = datetime.now(timezone.utc)
        if self.summary_hour is not None and day.hour >= self.summary_hour and self.summary_day != day.strftime("%Y-%m-%d"):
            self.summary_day = day.strftime("%Y-%m-%d")
            notify.send(summary(now, day))
        self.save()

    def loop(self) -> None:
        while True:
            self.look()
            time.sleep(self.every * 60)


def page(w: Watch) -> str:
    with w.lock:
        now, checked, err = dict(w.now), w.checked_at, w.error
    rows = []
    for p in sorted(now.values(), key=lambda p: -(p["value_usd"] or 0)):
        state = "—" if not p["cl"] else ("<span class=ok>In range</span>" if p["in_range"] else "<span class=bad>Out of range</span>")
        apr = f"{p['apr']:.1f}%" if p["apr"] is not None else "—"
        name = f"{p['symbol']} #{p['id']}" if p["cl"] else p["symbol"]
        rows.append(
            "<tr>"
            f"<td>{html.escape(name)}<div class=sub>{html.escape(short(p['wallet']))}{' · staked' if p['staked'] else ''}</div></td>"
            f"<td>{state}</td><td class=n>{usd(p['value_usd'])}</td><td class=n>{apr}</td>"
            f"<td class=n>{usd(p['fees_usd'])}<div class=sub>fees</div></td>"
            f"<td class=n>{p['emissions']:,.2f} {html.escape(p['emissions_symbol'])}<div class=sub>{usd(p['emissions_usd'])}</div></td>"
            "</tr>"
        )
    when = datetime.fromtimestamp(checked, timezone.utc).strftime("%H:%M UTC, %b %d") if checked else "not yet"
    sends = ", ".join(notify.configured()) or "the logs only (add Telegram or Discord to get alerts)"
    body = (
        f"<table><thead><tr><th>Position</th><th>Range</th><th class=n>Value</th><th class=n>APR</th><th class=n>Unclaimed</th><th class=n>Emissions</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
        if rows
        else "<p class=empty>No positions found for these wallets yet.</p>"
    )
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta http-equiv=refresh content=60><title>Aerodrome positions</title><style>
body{{font:15px/1.5 system-ui,sans-serif;margin:0;background:#0d1117;color:#e6edf3}}main{{max-width:960px;margin:0 auto;padding:32px 20px}}
h1{{font-size:22px;margin:0 0 4px}}.meta{{color:#8b949e;margin:0 0 24px}}table{{width:100%;border-collapse:collapse}}
th,td{{text-align:left;padding:10px 8px;border-bottom:1px solid #21262d;vertical-align:top}}th{{color:#8b949e;font-weight:500;font-size:13px}}
.n{{text-align:right;font-variant-numeric:tabular-nums}}.sub{{color:#8b949e;font-size:12px}}.ok{{color:#3fb950}}.bad{{color:#f85149;font-weight:600}}
.err{{background:#3d1d20;border-radius:8px;padding:10px 14px;margin:0 0 20px}}.empty{{color:#8b949e}}</style></head><body><main>
<h1>Aerodrome positions</h1><p class=meta>{len(w.wallets)} wallet{'s' if len(w.wallets) != 1 else ''} · checked {when}, every {w.every:g} min · alerts go to {html.escape(sends)}. Read-only: this never holds a key.</p>
{f'<p class=err>The last check failed: {html.escape(err)}. It tries again in a few minutes.</p>' if err else ''}{body}</main></body></html>"""


def serve(w: Watch) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path, _, query = self.path.partition("?")
            if path == "/health":
                return self.reply(200, "application/json", b'{"ok": true}')
            need = os.environ.get("PAGE_KEY")
            if need and f"key={need}" not in query.split("&"):
                return self.reply(401, "text/plain", b"Add ?key= with this watcher's PAGE_KEY to see it.")
            self.path = path
            if self.path == "/api/positions":
                with w.lock:
                    data = {"checkedAt": w.checked_at, "error": w.error, "positions": list(w.now.values())}
                return self.reply(200, "application/json", json.dumps(data).encode())
            if self.path in ("/", "/index.html"):
                return self.reply(200, "text/html; charset=utf-8", page(w).encode())
            return self.reply(404, "text/plain", b"Not found")

        def reply(self, code: int, kind: str, body: bytes) -> None:
            self.send_response(code)
            self.send_header("content-type", kind)
            self.send_header("cache-control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8000"))), Handler).serve_forever()


if __name__ == "__main__":
    watch = Watch()
    threading.Thread(target=watch.loop, daemon=True).start()
    serve(watch)
