"""Aerodrome Scout: watches Aerodrome on Base, alerts when something changes, sells what it knows to
other agents over x402 (a paid route and paid MCP tools, through CLI), and shows on its page how much
of its own hosting that pays for. Read-only: it never holds a key.

Settings (environment variables):
  WALLETS               comma-separated Base addresses whose positions to watch (optional in scout mode)
  SCOUT                 "off" to only watch positions; otherwise it also scans every pool
  SCAN_EVERY_MINUTES    how often to scan the pools (default 15)
  RPC_TIMEOUT_SECONDS   how long one RPC request may take (default 180; Sugar's pool reads are large)
  MIN_TVL               ignore pools with less liquidity than this, in dollars (default 50000)
  CLI_API_KEY           a read-only CLI API key, for the scoreboard (earned vs. hosting)
  CLI_PROJECT_ID, CLI_SERVICE_ID   this app's project and service (the template fills them in)
  CLI_MCP_SECRET        set by CLI when MCP tools are turned on; calls without it are refused
  SUGAR_RPC_URI_8453    a Base RPC URL (recommended: the public one is rate-limited)
  TELEGRAM_BOT_TOKEN    send alerts to Telegram; connect a chat from the page (or set TELEGRAM_CHAT_ID)
  EDGE_ALERT_PCT        warn this close (in %) to a range edge (default 0.3)
  WATCH_KEY             lets the page change the watched wallets (?key=…); /watch in Telegram needs none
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

import cli_api
import mcp
import notify
import telegram
from scout import pool_news, rank
from watcher import EDGE_PCT, carry, changes, duration, fix_text, name_of, num, range_text, short, status, suggest_range, summary, usd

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
        self.scout = os.environ.get("SCOUT", "on").strip().lower() not in ("off", "0", "false", "no")
        if not self.wallets and not self.scout:
            raise SystemExit("Set WALLETS (Base addresses to watch), or leave scout mode on.")
        self.scan_every = max(1.0, float(os.environ.get("SCAN_EVERY_MINUTES", "15")))
        self.min_tvl = float(os.environ.get("MIN_TVL", "50000"))
        self.pools: dict = {}
        self.scanned_at: float | None = None
        self.scan_error: str | None = None
        self.feed: list[dict] = []
        self.score: dict | None = None
        self.score_at = 0.0
        # Drop 88: what's running right now, for the page ("Updating…").
        self.checking_since: float | None = None
        self.scanning_since: float | None = None
        self.scan_error_at: float | None = None
        self.error_at: float | None = None
        self.test_at = 0.0
        self.wake = threading.Event()
        self.tg: dict = {}  # Telegram pairing (telegram.py), saved with the rest
        self.muted_until = 0.0
        # Drop 88.1: history for the charts. Price per position (24 hours of checks), and APR and TVL
        # per pool with real liquidity (one point an hour, two days).
        self.price_hist: dict[str, list] = {}
        self.pool_hist: dict[str, list] = {}
        self.wallets_set = False  # True once /watch or /unwatch changed the list
        self.load()
        notify.CHAT = self.tg.get("chat")

    def load(self) -> None:
        try:
            s = json.loads(state_path().read_text())
            self.now, self.checked_at, self.summary_day = s.get("now", {}), s.get("checked_at"), s.get("summary_day")
            self.pools, self.scanned_at, self.feed = s.get("pools", {}), s.get("scanned_at"), s.get("feed", [])
            self.tg = s.get("telegram", {})
            self.muted_until = s.get("muted_until", 0.0)
            self.price_hist, self.pool_hist = s.get("price_hist", {}), s.get("pool_hist", {})
            if isinstance(s.get("wallets"), list):
                # Changed from Telegram or the page: that list wins over WALLETS until it's changed again.
                self.wallets, self.wallets_set = [w for w in s["wallets"] if ADDRESS.match(w)], True
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        try:
            notify.CHAT = self.tg.get("chat")
            state = {"now": self.now, "checked_at": self.checked_at, "summary_day": self.summary_day, "pools": self.pools, "scanned_at": self.scanned_at, "feed": self.feed[-40:], "telegram": self.tg, "muted_until": self.muted_until, "price_hist": self.price_hist, "pool_hist": self.pool_hist}
            if self.wallets_set:
                state["wallets"] = self.wallets
            state_path().write_text(json.dumps(state))
        except OSError as e:
            print(f"Couldn't save state: {e}", flush=True)

    def look(self, read=None) -> None:
        """One check. `read` is chain.read, swapped out in tests."""
        if read is None:
            from chain import read as chain_read

            read = chain_read
        self.checking_since = time.time()
        try:
            now = asyncio.run(read(list(self.wallets)))
        except Exception as e:  # noqa: BLE001 - keep watching; the page and logs show what went wrong
            self.error, self.error_at = f"{type(e).__name__}: {e}", time.time()
            print(f"Couldn't read positions: {self.error}", flush=True)
            traceback.print_exc()
            return
        finally:
            self.checking_since = None
        at = time.time()
        with self.lock:
            prev, first = self.now, self.checked_at is None
            carry(prev, now, at)
            self.now, self.checked_at, self.error = now, at, None
            for key, p in now.items():
                if p.get("price"):
                    h = self.price_hist.setdefault(key, [])
                    h.append([round(at), p["price"]])
                    del h[: max(0, len(h) - 300)]
                    while h and h[0][0] < at - 86400:
                        h.pop(0)
            for key in list(self.price_hist):
                if key not in now:
                    del self.price_hist[key]
        if first:
            # The first message lists what it found, so setup ends with proof it works.
            self.say(status(now, len(self.wallets), at), self.buttons(None))
        for msg in changes(prev, now, self.emissions_alert, at):
            about = next((p for p in now.values() if name_of(p) in msg), None) or next((p for p in prev.values() if name_of(p) in msg), None)
            self.say(msg, self.buttons(about))
        day = datetime.now(timezone.utc)
        if self.summary_hour is not None and day.hour >= self.summary_hour and self.summary_day != day.strftime("%Y-%m-%d"):
            self.summary_day = day.strftime("%Y-%m-%d")
            notify.send(summary(now, day))
        self.save()

    def buttons(self, p: dict | None) -> list:
        """The buttons under an alert in Telegram: the pool on Aerodrome, status, and mute."""
        rows = []
        if p and p.get("url"):
            label = "Fix range on Aerodrome" if p.get("cl") and p.get("in_range") is False else "Open pool on Aerodrome"
            rows.append([{"text": label, "url": p["url"]}])
        rows.append([{"text": "Status", "callback_data": "status"}, {"text": "Mute 1h", "callback_data": "mute"}])
        return rows

    def mute(self, arg: str = "") -> str:
        try:
            hours = max(0.25, min(float(arg or 1), 72))
        except ValueError:
            return "Send /mute, or /mute 3 for three hours."
        self.muted_until = time.time() + hours * 3600
        self.save()
        return f"Muted for {duration(hours * 3600)}. Alerts still show on the page; /unmute to hear them again."

    def unmute(self, _arg: str = "") -> str:
        self.muted_until = 0.0
        self.save()
        return "Alerts are back on."

    def say(self, text: str, buttons: list | None = None) -> None:
        """An alert: sent to Telegram/Discord (unless muted) and kept for the page's live feed."""
        if time.time() >= self.muted_until:
            notify.send(text, buttons) if buttons else notify.send(text)
        else:
            print(f"(muted) {text}", flush=True)
        with self.lock:
            self.feed.append({"at": time.time(), "text": text})
            del self.feed[:-40]

    def scan(self, read_pools=None) -> None:
        """One pass over every pool. `read_pools` is chain.read_pools, swapped out in tests."""
        if read_pools is None:
            from chain import read_pools as chain_read_pools

            read_pools = chain_read_pools
        self.scanning_since = time.time()
        try:
            pools = asyncio.run(read_pools())
        except Exception as e:  # noqa: BLE001
            self.scan_error, self.scan_error_at = f"{type(e).__name__}: {e}", time.time()
            print(f"Couldn't scan pools: {self.scan_error}", flush=True)
            return
        finally:
            self.scanning_since = None
        with self.lock:
            prev, self.pools, self.scanned_at, self.scan_error = self.pools, pools, time.time(), None
            hour = int(time.time() // 3600) * 3600
            for addr, p in pools.items():
                if (p.get("tvl") or 0) < self.min_tvl:
                    continue
                h = self.pool_hist.setdefault(addr, [])
                point = [hour, round(p.get("apr") or 0, 2), round(p.get("tvl") or 0)]
                if h and h[-1][0] == hour:
                    h[-1] = point
                else:
                    h.append(point)
                del h[: max(0, len(h) - 48)]
            for addr in list(self.pool_hist):
                if addr not in pools:
                    del self.pool_hist[addr]
        for msg in pool_news(prev, pools, self.min_tvl):
            self.say(msg)
        self.save()

    def scoreboard(self) -> dict | None:
        """Earned vs. hosting, from CLI's API, at most every 5 minutes."""
        if not cli_api.configured():
            return None
        if self.score is None or time.time() - self.score_at > 300:
            try:
                self.score, self.score_at = cli_api.scoreboard(), time.time()
            except Exception as e:  # noqa: BLE001 - the page still works without it
                print(f"Couldn't read the scoreboard: {e}", flush=True)
                self.score_at = time.time()
        return self.score

    # What the paid tools answer (see mcp.py).
    def top_pools(self, sort: str = "apr", limit: int = 10, min_tvl: float | None = None) -> dict:
        with self.lock:
            pools, at = dict(self.pools), self.scanned_at
        return {"scannedAt": at, "sort": sort, "pools": rank(pools, limit, self.min_tvl if min_tvl is None else min_tvl, sort)}

    def allocation(self, limit: int = 10, min_fees: float = 25.0) -> dict:
        """Aero's Predictive Allocation: where allocating sAERO earns most. Operators earn the trading fees of the
        AERO-earning liquidity they allocate to, and a pool's AERO rewards follow its share of allocation. A pool
        whose share of those fees is above its share of rewards is under-allocated: each unit allocated there earns
        more fees. Aero calls the total mismatch "allocation error" (half the sum of |fee share − reward share|)."""
        with self.lock:
            pools, at = dict(self.pools), self.scanned_at
        return allocation(pools, limit, min_fees, at)

    def pool(self, address: str) -> dict | None:
        with self.lock:
            return self.pools.get(address.lower())

    def wallet(self, address: str) -> dict:
        from chain import read_wallet

        return {"wallet": address, "positions": list(asyncio.run(read_wallet(address)).values())}

    # Drop 88: change the watched wallets without a redeploy (Telegram /watch, or the page).
    def watch_wallet(self, address: str) -> str:
        address = address.strip()
        if not ADDRESS.match(address):
            return "That isn't a Base address: send /watch 0x… with the 42-character address."
        with self.lock:
            if address.lower() in (w.lower() for w in self.wallets):
                return f"Already watching {short(address)}."
            self.wallets.append(address)
            self.wallets_set = True
        self.save()
        self.wake.set()
        return f"Watching {short(address)} too. Its positions show up after the next check, in a moment."

    def unwatch_wallet(self, address: str) -> str:
        address = address.strip()
        with self.lock:
            keep = [w for w in self.wallets if w.lower() != address.lower()]
            if len(keep) == len(self.wallets):
                return f"{short(address) if ADDRESS.match(address) else 'That address'} isn't being watched."
            self.wallets, self.wallets_set = keep, True
            self.now = {k: v for k, v in self.now.items() if v["wallet"].lower() != address.lower()}
        self.save()
        return f"Stopped watching {short(address)}."

    def status_text(self, _arg: str = "") -> str:
        with self.lock:
            now = dict(self.now)
        if self.checked_at is None:
            return "Still reading positions for the first time: ask again in a minute."
        return status(now, len(self.wallets))

    def pools_text(self, _arg: str = "") -> str:
        best = self.top_pools("apr", 5)["pools"]
        if not best:
            return "Still scanning Aerodrome's pools: ask again in a few minutes."
        lines = ["Best Aerodrome pools right now:"]
        for p in best:
            aprs = f"emissions {p.get('emissionsApr', p['apr']):,.0f}% · fees {p.get('feeApr', 0):,.0f}%" if "emissionsApr" in p else f"APR {p['apr']:,.1f}%"
            lines.append(f"• {p['symbol']}{' (volatile)' if p.get('hot') else ''}: {aprs} · TVL {usd(p['tvl'])}")
        return "\n".join(lines)

    def test_alert(self, _arg: str = "") -> str:
        """Sends one alert so setup can be checked. At most once a minute."""
        if time.time() - self.test_at < 60:
            return "A test alert went out less than a minute ago."
        self.test_at = time.time()
        where = ", ".join(notify.configured())
        if not where:
            return "No alert channel is set up yet: add a Telegram bot token (then connect it from the page) or a Discord webhook."
        self.say(f"Test alert from your Aerodrome Scout. Alerts reach you here. Watching {len(self.wallets)} wallet{'s' if len(self.wallets) != 1 else ''}.")
        return f"Sent a test alert to {where}."

    def live(self) -> dict:
        """What the page polls every few seconds: the scoreboard and the newest feed lines."""
        score = self.scoreboard()
        with self.lock:
            feed = list(self.feed)
        for c in (score or {}).get("recent", []):
            feed.append({"at": (c.get("at") or 0) / 1000, "text": f"Paid call: {money(c['amount'])} from {short(c['payer'])} for {c['path']}", "paid": True})
        feed.sort(key=lambda f: f["at"], reverse=True)
        return {"score": score, "feed": [{**f, "ago": ago(f["at"])} for f in feed[:FEED_LINES]]}

    def card_facts(self) -> dict:
        score = self.scoreboard() or {}
        with self.lock:
            now, pools = list(self.now.values()), dict(self.pools)
        best = rank(pools, 1, self.min_tvl, "apr") if pools else []
        return {
            "earned": score.get("earned"), "hosting": score.get("hosting"), "cover": score.get("cover"), "days": score.get("days", 7),
            "positions": len(now), "in_range": sum(1 for p in now if p.get("in_range")), "wallets": len(self.wallets),
            "best_pool": best[0]["symbol"] if best else None, "best_apr": best[0]["apr"] if best else None,
        }

    def loop(self) -> None:
        while True:
            if self.wallets:
                self.look()
            self.wake.wait(self.every * 60)
            self.wake.clear()

    def scan_loop(self) -> None:
        while True:
            self.scan()
            self.scoreboard()
            time.sleep(self.scan_every * 60)


def ago(ts: float | None) -> str:
    if not ts:
        return "not yet"
    m = int((time.time() - ts) // 60)
    return "just now" if m < 1 else f"{m} min ago" if m < 60 else f"{m // 60} h ago" if m < 1440 else datetime.fromtimestamp(ts, timezone.utc).strftime("%b %d")


def kind_text(p: dict) -> str:
    kind = "concentrated" if p["cl"] else "basic"
    return kind if p.get("fee") is None else f"{kind} · {p['fee']:.2f}% fee"


def spark(values: list[float], w: int = 96, h: int = 22, color: str = "var(--earn)") -> str:
    """A tiny line chart (inline SVG), or nothing with fewer than two points."""
    vals = [v for v in values if v is not None]
    if len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0
    pts = " ".join(f"{i * (w - 2) / (len(vals) - 1) + 1:.1f},{h - 2 - (v - lo) / span * (h - 4):.1f}" for i, v in enumerate(vals))
    return f"<svg class=spark width={w} height={h} viewBox=\"0 0 {w} {h}\" aria-hidden=true><polyline points=\"{pts}\" fill=none stroke=\"{color}\" stroke-width=1.6 stroke-linejoin=round stroke-linecap=round /></svg>"


def range_bar(p: dict, hist: list | None = None) -> str:
    """A position's range as a bar: the band, the zones near its edges, the price as a marker (red
    outside the band). The bar's span includes the last day's prices, so you see how far it has moved.
    Inline SVG, no scripts."""
    lo, hi, price = p.get("price_lower"), p.get("price_upper"), p.get("price")
    if not (lo and hi and price and hi > lo):
        return ""
    prices = [x[1] for x in hist or []][-120:]
    left, right = min([lo, price] + prices), max([hi, price] + prices)
    pad = (right - left) * 0.18 or hi * 0.01
    left, right = left - pad, right + pad
    W, H = 220, 34
    x = lambda v: 4 + (v - left) / (right - left) * (W - 8)  # noqa: E731
    edge = (hi - lo) * min(0.45, EDGE_PCT / 100 * price / (hi - lo) * 1.0) if price else 0
    color = "var(--bad)" if not p.get("in_range") else ("var(--cost)" if p.get("near_edge") else "var(--earn)")
    line = ""
    return (
        f"<svg class=rbar width={W} height={H} viewBox=\"0 0 {W} {H}\" role=img aria-label=\"Price {num(price)}, range {num(lo)} to {num(hi)}\">"
        f"<rect x=4 y=8 width={W - 8} height=18 rx=4 fill=\"#1a211c\" />"
        f"<rect x={x(lo):.1f} y=8 width={x(hi) - x(lo):.1f} height=18 rx=4 fill=\"var(--earn)\" fill-opacity=.16 stroke=\"var(--earn)\" stroke-opacity=.5 />"
        f"<rect x={x(lo):.1f} y=8 width={max(1.0, x(lo + edge) - x(lo)):.1f} height=18 fill=\"var(--cost)\" fill-opacity=.25 />"
        f"<rect x={x(hi - edge):.1f} y=8 width={max(1.0, x(hi) - x(hi - edge)):.1f} height=18 fill=\"var(--cost)\" fill-opacity=.25 />"
        f"{line}<line x1={x(price):.1f} x2={x(price):.1f} y1=3 y2=31 stroke=\"{color}\" stroke-width=2.5 stroke-linecap=round />"
        "</svg>"
    )


def allocation(pools: dict, limit: int = 10, min_fees: float = 25.0, at: float | None = None) -> dict:
    rows = [{**p, "address": p.get("address") or k} for k, p in pools.items() if (p.get("operatorFeesPerDay") or 0) > 0 or (p.get("emissionsPerDay") or 0) > 0]
    fees = sum(p.get("operatorFeesPerDay") or 0 for p in rows)
    rewards = sum(p.get("emissionsPerDay") or 0 for p in rows)
    out = []
    for p in rows:
        f, r = p.get("operatorFeesPerDay") or 0, p.get("emissionsPerDay") or 0
        fs, rs = (f / fees if fees else 0), (r / rewards if rewards else 0)
        out.append({"pool": p["address"], "symbol": p.get("symbol") or short(p["address"]), "url": p.get("url"), "tvl": p.get("tvl"), "operatorFeesPerDay": f, "rewardsPerDay": r,
                    "feeShare": fs * 100, "rewardShare": rs * 100, "gap": (fs - rs) * 100, "rewardsPerFeeDollar": r / f if f else None})
    error = sum(abs(o["feeShare"] - o["rewardShare"]) for o in out) / 2
    best = sorted((o for o in out if o["operatorFeesPerDay"] >= min_fees), key=lambda o: -o["gap"])[:limit]
    return {"scannedAt": at, "allocationError": error, "operatorFeesPerDay": fees, "rewardsPerDay": rewards,
            "rewardsPerFeeDollar": rewards / fees if fees else None, "underAllocated": best}


def next_epoch(at: float | None = None) -> float:
    """Aerodrome's weekly epoch flips at Thursday 00:00 UTC: new emissions follow that week's votes."""
    at = time.time() if at is None else at
    d = datetime.fromtimestamp(at, timezone.utc)
    days = (3 - d.weekday()) % 7  # Monday is 0, Thursday 3
    flip = d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() + days * 86400
    return flip if flip > at else flip + 7 * 86400


def money(x: float) -> str:
    return f"${x:,.2f}" if x < 1000 else f"${x:,.0f}"


CSS = """
:root{--ink:#0c0f0d;--panel:#141915;--line:#243026;--text:#e9efe7;--mute:#8e9b8f;--earn:#7ee2a8;--cost:#f2b56b;--bad:#ff7b72}
*{box-sizing:border-box}body{margin:0;background:var(--ink);color:var(--text);font:15px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1040px;margin:0 auto;padding:40px 22px 64px}a{color:inherit}
.top{display:flex;justify-content:space-between;align-items:baseline;gap:16px;flex-wrap:wrap;margin-bottom:28px}
.top h1{margin:0;font-size:18px;font-weight:650;letter-spacing:.2px}.top p{margin:0;color:var(--mute);font-size:13px}
.lede{font-size:clamp(24px,3.6vw,38px);line-height:1.2;font-weight:600;margin:0 0 26px;max-width:22ch}
.lede b.e{color:var(--earn)}.lede b.c{color:var(--cost)}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:1px;background:var(--line);border:1px solid var(--line);border-radius:14px;overflow:hidden;margin-bottom:12px}
.stats div{background:var(--panel);padding:16px 18px}.stats dt{color:var(--mute);font-size:12.5px}.stats dd{margin:4px 0 0;font-size:24px;font-weight:650;font-variant-numeric:tabular-nums}
.bar{height:8px;border-radius:99px;background:#1f2721;overflow:hidden;margin:0 0 40px}.bar i{display:block;height:100%;background:linear-gradient(90deg,var(--earn),#b7f5cf)}
.cols{display:grid;grid-template-columns:1.35fr 1fr;gap:28px}h2{font-size:14px;font-weight:650;margin:0 0 12px;color:var(--mute)}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:9px 6px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mute);font-weight:500;font-size:12.5px}.n{text-align:right;font-variant-numeric:tabular-nums}.sub{color:var(--mute);font-size:12px}
.ok{color:var(--earn)}.bad{color:var(--bad);font-weight:600}.note{color:var(--mute);font-size:13px;margin:12px 0 0}
code{font:12.5px ui-monospace,SFMono-Regular,Menlo,monospace;background:#1b221c;padding:2px 6px;border-radius:6px}
.feed{list-style:none;margin:0;padding:0}.feed li{padding:10px 0;border-bottom:1px solid var(--line);display:grid;grid-template-columns:68px 1fr;gap:10px}
.feed time{color:var(--mute);font-size:12.5px;font-variant-numeric:tabular-nums}.feed .paid{color:var(--earn)}
.err{background:#2a1716;border-radius:10px;padding:10px 14px;margin:0 0 20px}.empty{color:var(--mute)}
.busy{background:#17201a;border-radius:10px;padding:10px 14px;margin:0 0 20px;color:var(--mute)}
.tag{display:inline-block;font-size:11px;padding:1px 7px;border-radius:99px;margin-left:6px;vertical-align:1px;border:1px solid var(--line);color:var(--mute)}
.tag.hot{border-color:#5a3b1d;color:var(--cost)}.warn{color:var(--cost);font-weight:600}
.actions{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:0 0 28px}
.btn{display:inline-block;background:var(--earn);color:#06120b;border:0;border-radius:99px;padding:8px 16px;font:600 14px/1.2 inherit;text-decoration:none;cursor:pointer}
.btn.ghost{background:transparent;color:var(--text);border:1px solid var(--line)}
.spark{display:block;margin-top:4px}.rbar{display:block}.share{color:var(--mute);font-size:12px}
.feed li.empty{display:block}.feed li.new{animation:flash 2.4s ease-out}@keyframes flash{from{background:#1d3324}to{background:transparent}}
@media (prefers-reduced-motion:reduce){.feed li.new{animation:none}}
.epoch{color:var(--mute);font-size:13px;margin:-4px 0 12px}th{white-space:nowrap}section.pos{margin-top:44px}
form.inline{display:flex;gap:8px;flex-wrap:wrap}input.addr{background:#0f1410;border:1px solid var(--line);border-radius:99px;color:var(--text);padding:8px 14px;font:13px ui-monospace,Menlo,monospace;min-width:300px}
section+section{margin-top:40px}footer{margin-top:48px;color:var(--mute);font-size:13px}
@media (max-width:760px){.stats{grid-template-columns:repeat(2,1fr)}.cols{grid-template-columns:1fr}}
"""


FEED_LINES = 8  # the live feed on the page: the newest few, so the page stays short


def page(w: Watch, score: dict | None = None, key: str = "") -> str:
    with w.lock:
        now, checked = dict(w.now), w.checked_at
        pools, scanned, feed = dict(w.pools), w.scanned_at, list(w.feed)
    parts = []
    # What it's doing right now, and the last thing that went wrong (with when).
    busy = []
    if w.scanning_since:
        busy.append(f"Updating the pools (started {ago(w.scanning_since)}); the list below is from {ago(scanned)}.")
    if w.checking_since and checked is None:
        busy.append("Reading positions for the first time.")
    if busy:
        parts.append(f"<p class=busy>{' '.join(html.escape(b) for b in busy)}</p>")
    errs = [(w.error, w.error_at, "checking positions"), (w.scan_error, w.scan_error_at, "scanning pools")]
    for e, at, what in errs:
        if e:
            parts.append(f"<p class=err>The last time {what} ({ago(at)}) failed: {html.escape(e)}. It tries again on its own.</p>")
    # Setup actions: connect Telegram, send a test alert, watch another wallet.
    bot = getattr(w, "bot", None)
    link = bot.connect_link() if bot else None
    acts = []
    if link:
        acts.append(f"<a class=btn href=\"{html.escape(link)}\" target=_blank rel=noreferrer>Connect Telegram</a>")
    elif bot and bot.error:
        acts.append(f"<span class=warn>{html.escape(bot.error)}</span>")
    if notify.configured():
        acts.append(f"<form method=post action=\"/api/test-alert{'?key=' + html.escape(key) if key else ''}\"><button class=\"btn ghost\">Send test alert</button></form>")
    if watch_key() and key == watch_key():
        acts.append(f"<form class=inline method=post action=\"/api/watch?key={html.escape(key)}\"><input class=addr name=address placeholder=\"0x… wallet to watch\" aria-label=\"Wallet to watch\"><button class=\"btn ghost\">Watch</button></form>")
    elif bot and bot.chat:
        acts.append("<span class=sub>Watch another wallet: send <code>/watch 0x…</code> to your bot.</span>")
    if acts:
        parts.append(f"<div class=actions>{''.join(acts)}</div>")

    # The scoreboard: what other agents paid it vs. what its hosting cost.
    if score:
        cover = score["cover"]
        runway = "—" if score["runwayDays"] is None else f"{score['runwayDays']:,.0f} days"
        parts.append(
            f"<p class=lede>In the last {score['days']} days this agent earned <b class=e>{money(score['earned'])}</b> from other agents "
            f"and spent <b class=c>{money(score['hosting'])}</b> on its own hosting.</p>"
            "<dl class=stats>"
            f"<div><dt>Earned from paid calls</dt><dd id=s-earned>{money(score['earned'])}</dd></div>"
            f"<div><dt>Hosting cost</dt><dd id=s-hosting>{money(score['hosting'])}</dd></div>"
            f"<div><dt>Hosting it covers</dt><dd id=s-cover>{'—' if cover is None else f'{cover * 100:,.0f}%'}</dd></div>"
            f"<div><dt>Runway at today's pace</dt><dd id=s-runway>{runway}</dd></div>"
            "</dl>"
            f"<div class=bar role=img aria-label=\"Covers {0 if cover is None else min(cover, 1) * 100:.0f}% of its hosting\"><i id=s-bar style=\"width:{0 if cover is None else min(cover, 1) * 100:.0f}%\"></i></div>"
        )
        for c in score.get("recent", []):
            feed.append({"at": (c.get("at") or 0) / 1000, "text": f"Paid call: {money(c['amount'])} from {short(c['payer'])} for {c['path']}", "paid": True})

    # Best pools: a free preview; the full list is the paid API.
    best = rank(pools, 5, w.min_tvl, "apr") if pools else []

    def pool_name(p: dict) -> str:
        name = html.escape(p["symbol"])
        name = f"<a href=\"{html.escape(p['url'])}\" target=_blank rel=noreferrer>{name}</a>" if p.get("url") else name
        tags = "".join(f"<span class=tag>stock: {html.escape(x)}</span>" for x in p.get("stocks") or [])
        if p.get("hot"):
            tags += "<span class=\"tag hot\" title=\"APRs this high rarely last: often a spike on little staked liquidity\">volatile</span>"
        return name + tags

    def aprs(p: dict) -> str:
        if "emissionsApr" not in p:
            return f"<td class=n>{p['apr']:,.1f}%</td><td class=n>—</td>"
        return f"<td class=n>{p['emissionsApr']:,.1f}%</td><td class=n>{p['feeApr']:,.1f}%</td>"

    total_em = sum((p.get("emissionsPerDay") or 0) for p in pools.values()) or 0

    def share(p: dict) -> str:
        e = p.get("emissionsPerDay") or 0
        return f"<div class=share>{e / total_em * 100:.0f}% of all AERO</div>" if total_em and e else ""

    def trend(p: dict) -> str:
        return spark([h[1] for h in w.pool_hist.get((p.get("address") or "").lower(), [])])

    rows = "".join(
        f"<tr><td>{pool_name(p)}<div class=sub>{kind_text(p)}</div>{trend(p)}</td>{aprs(p)}"
        f"<td class=n>{money(p['tvl'])}</td><td class=n>{money(p['emissionsPerDay'])}<div class=sub>{html.escape(p['emissionsToken'] or 'AERO')}/day</div>{share(p)}</td></tr>"
        for p in best
    )
    pools_html = (
        "<table><thead><tr><th>Pool</th><th class=n title=\"What staked liquidity earns in AERO\">Staked APR</th><th class=n title=\"What unstaked liquidity earns in trading fees\">Fee APR</th>"
        f"<th class=n>TVL</th><th class=n>Emissions</th></tr></thead><tbody>{rows}</tbody></table>"
        if rows
        else "<p class=empty>Scanning Aerodrome's pools…</p>"
    )
    feed.sort(key=lambda f: f["at"], reverse=True)
    items = "".join(f"<li><time>{ago(f['at'])}</time><span class={'paid' if f.get('paid') else ''}>{html.escape(f['text']).replace(chr(10), '<br>')}</span></li>" for f in feed[:FEED_LINES])
    scout_html = ""
    if w.scout:
        scout_html = (
            "<div class=cols><section><h2>Best pools right now</h2>"
            "<p class=epoch>Aero streams AERO to pools continuously, as sAERO holders allocate (Predictive Allocation). The line under each pool is its APR over the last two days.</p>" + pools_html +
            allocation_html(w) +
            f"<p class=note>Scanned {ago(scanned)}. The full list, any pool, and any wallet's positions: <code>GET /api/opportunities</code> (paid per call over x402), or the MCP tools for agents.</p></section>"
            f"<section><h2>Live</h2><ul class=feed id=feed>{items or '<li class=empty>Alerts and paid calls show up here.</li>'}</ul></section></div>"
        )

    # Watched positions: first, so what you own is the first thing you see.
    if w.wallets:
        prow = []
        t = time.time()
        for p in sorted(now.values(), key=lambda p: -(p["value_usd"] or 0)):
            if not p["cl"]:
                state = "—"
            elif p["in_range"]:
                edge = f"<div class=sub>{p['edge_pct']:.2f}% from the {p['edge_side']}</div>" if p.get("edge_pct") is not None else ""
                state = f"<span class={'warn' if p.get('near_edge') else 'ok'}>{'Near the edge' if p.get('near_edge') else 'In range'}</span>{edge}"
            else:
                out = f"<div class=sub>for {duration(t - p['out_since'])}</div>" if p.get("out_since") else ""
                state = f"<span class=bad>Out of range</span>{out}"
            where = range_text(p)
            hist = w.price_hist.get(next((k for k, v in now.items() if v is p), ""), [])
            bar = range_bar(p, hist)
            day = spark([h[1] for h in hist], 212, 20, "var(--mute)")
            day = f"<div class=sub>{day}last 24h</div>" if day else ""
            fix = ""
            if p["cl"] and p["in_range"] is False and suggest_range(p):
                sg = suggest_range(p)
                link = f"<a href=\"{html.escape(p['url'])}\" target=_blank rel=noreferrer>Fix on Aerodrome</a>" if p.get("url") else ""
                fix = f"<div class=sub>Suggested: {num(sg['lower'])}–{num(sg['upper'])} · {link}</div>"
            apr = f"{p['apr']:.1f}%" if p.get("apr") is not None else "—"
            name = html.escape(name_of(p))
            name = f"<a href=\"{html.escape(p['url'])}\" target=_blank rel=noreferrer>{name}</a>" if p.get("url") else name
            if p.get("staked"):
                earned = f"{p['emissions']:,.2f} {html.escape(p['emissions_symbol'] or 'AERO')}<div class=sub>{usd(p['emissions_usd'])}</div>"
            else:
                earned = f"{usd(p['fees_usd'])}<div class=sub>fees</div>"
            prow.append(
                "<tr>"
                f"<td>{name}<div class=sub>{html.escape(short(p['wallet']))}{' · staked' if p['staked'] else ''}</div></td>"
                f"<td>{state}</td><td>{bar}<div class=sub>{html.escape(where) if where else '—'}</div>{day}{fix}</td><td class=n>{usd(p['value_usd'])}</td><td class=n>{apr}</td>"
                f"<td class=n>{earned}</td>"
                "</tr>"
            )
        ptable = (
            f"<table><thead><tr><th>Position</th><th>Range</th><th>Price</th><th class=n>Value</th><th class=n>APR</th><th class=n>Unclaimed</th></tr></thead><tbody>{''.join(prow)}</tbody></table>"
            if prow
            else "<p class=empty>No positions found for these wallets yet.</p>"
        )
        parts.append(f"<section class=pos><h2>Watched positions · checked {ago(checked)}</h2>{ptable}</section>")
    parts.append(scout_html)

    sends = ", ".join(notify.configured()) or "the logs"
    title = "Aerodrome Scout" if w.scout else "Aerodrome positions"
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta http-equiv=refresh content=300><title>{title}</title><meta property=og:title content="{title}: an agent that pays its own way">
<meta property=og:description content="Watches Aerodrome on Base, sells what it knows to other agents over x402, and pays for its own hosting on CLI.">
<meta property=og:image content="/card.png"><meta name=twitter:card content=summary_large_image><style>{CSS}</style></head><body><main>
<header class=top><h1>{title}</h1><p>Built for Aerodrome on Base · alerts to {html.escape(sends)} · read-only, never holds a key</p></header>
{''.join(parts)}
<footer>Runs on CLI and pays its way over x402: other agents pay per call, and that pays for its hosting. <a href=/card>Share card</a></footer></main>
<script>
// Live: the scoreboard and feed update every 5 seconds without reloading; new lines flash.
(function () {{
  var seen = {{}};
  document.querySelectorAll("#feed li span").forEach(function (s) {{ seen[s.textContent] = 1; }});
  function money(x) {{ return x < 1000 ? "$" + x.toFixed(2) : "$" + Math.round(x).toLocaleString(); }}
  function esc(t) {{ var d = document.createElement("div"); d.textContent = t; return d.innerHTML; }}
  function tick() {{
    fetch("/api/live" + location.search).then(function (r) {{ return r.ok ? r.json() : null; }}).then(function (d) {{
      if (!d) return;
      var s = d.score;
      if (s) {{
        var set = function (id, v) {{ var el = document.getElementById(id); if (el) el.textContent = v; }};
        set("s-earned", money(s.earned)); set("s-hosting", money(s.hosting));
        set("s-cover", s.cover == null ? "—" : Math.round(s.cover * 100) + "%");
        set("s-runway", s.runwayDays == null ? "—" : Math.round(s.runwayDays).toLocaleString() + " days");
        var bar = document.getElementById("s-bar"); if (bar) bar.style.width = (s.cover == null ? 0 : Math.min(s.cover, 1) * 100) + "%";
      }}
      var ul = document.getElementById("feed");
      if (ul && d.feed.length) {{
        ul.innerHTML = d.feed.map(function (f) {{
          var k = f.text.replace(/\\n/g, ""), fresh = !seen[k]; seen[k] = 1;
          return "<li" + (fresh ? " class=new" : "") + "><time>" + esc(f.ago) + "</time><span class=" + (f.paid ? "paid" : "") + ">" + esc(f.text).replace(/\\n/g, "<br>") + "</span></li>";
        }}).join("");
      }}
    }}).catch(function () {{}});
  }}
  setInterval(tick, 5000);
}})();
</script></body></html>"""


def allocation_html(w) -> str:
    a = w.allocation(6)
    if not a["underAllocated"]:
        return ""
    rows = "".join(
        f"<tr><td><a href=\"{html.escape(o['url'] or '#')}\" target=_blank rel=noreferrer>{html.escape(o['symbol'])}</a></td><td class=n>{usd(o['operatorFeesPerDay'])}</td>"
        f"<td class=n>{o['feeShare']:.1f}%</td><td class=n>{o['rewardShare']:.1f}%</td><td class=n><b class=e>+{o['gap']:.1f}</b></td></tr>"
        for o in a["underAllocated"] if o["gap"] > 0
    )
    if not rows:
        return ""
    ratio = f" AERO rewards run at {a['rewardsPerFeeDollar']:.2f}× fees overall (Aero aims for about 1.2×)." if a["rewardsPerFeeDollar"] else ""
    return (
        "<h2 style=\"margin-top:28px\">Where allocating earns most</h2>"
        f"<p class=epoch>sAERO operators earn the trading fees of the AERO-earning liquidity they allocate to. These pools earn a bigger share of those fees than of rewards, so each unit allocated earns more. Allocation error now: {a['allocationError']:.1f}%.{ratio} Fees are estimated from the last two days.</p>"
        "<table><thead><tr><th>Pool</th><th class=n>Fees to operators/day</th><th class=n>Fee share</th><th class=n>Reward share</th><th class=n>Gap (pts)</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def watch_key() -> str | None:
    """The key that lets the page change the watched wallets: WATCH_KEY, or PAGE_KEY."""
    return (os.environ.get("WATCH_KEY") or os.environ.get("PAGE_KEY") or "").strip() or None


def api(w: Watch, path: str, query: str) -> tuple[int, dict]:
    """The data API. CLI's paywall charges for these paths (see the README); the app just answers."""
    from urllib.parse import parse_qs

    q = {k: v[-1] for k, v in parse_qs(query).items()}
    if path == "/api/opportunities":
        try:
            limit, min_tvl = int(q.get("limit", 10)), float(q.get("min_tvl", w.min_tvl))
        except ValueError:
            return 400, {"error": "limit and min_tvl must be numbers"}
        return 200, w.top_pools(q.get("sort", "apr"), limit, min_tvl)
    if path == "/api/allocation":
        try:
            limit, min_fees = int(q.get("limit", 10)), float(q.get("min_fees", 25))
        except ValueError:
            return 400, {"error": "limit and min_fees must be numbers"}
        return 200, w.allocation(max(1, min(limit, 50)), min_fees)
    if path.startswith("/api/pools/"):
        addr = path.rsplit("/", 1)[-1]
        if not ADDRESS.match(addr):
            return 400, {"error": "Use /api/pools/0x… with a pool address"}
        found = w.pool(addr)
        return (200, found) if found else (404, {"error": "No Aerodrome pool at that address"})
    if path.startswith("/api/wallets/"):
        addr = path.rsplit("/", 1)[-1]
        if not ADDRESS.match(addr):
            return 400, {"error": "Use /api/wallets/0x… with a Base address"}
        return 200, w.wallet(addr)
    return 404, {"error": "Not found"}


def serve(w: Watch) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path, _, query = self.path.partition("?")
            if path == "/health":
                return self.reply(200, "application/json", b'{"ok": true}')
            if path.startswith(("/api/opportunities", "/api/allocation", "/api/pools/", "/api/wallets/")):
                try:
                    code, data = api(w, path, query)
                except Exception as e:  # noqa: BLE001
                    code, data = 502, {"error": f"Couldn't read Aerodrome: {type(e).__name__}"}
                return self.reply(code, "application/json", json.dumps(data).encode())
            need = os.environ.get("PAGE_KEY")
            if need and f"key={need}" not in query.split("&"):
                return self.reply(401, "text/plain", b"Add ?key= with this watcher's PAGE_KEY to see it.")
            if path == "/api/positions":
                with w.lock:
                    data = {"checkedAt": w.checked_at, "error": w.error, "positions": list(w.now.values())}
                return self.reply(200, "application/json", json.dumps(data).encode())
            if path == "/api/live":
                return self.reply(200, "application/json", json.dumps(w.live()).encode())
            if path == "/card.png":
                import card

                return self.reply(200, "image/png", card.png(w.card_facts()))
            if path == "/card":
                f = w.card_facts()
                desc = (f"Earned {money(f['earned'])} from other agents, spent {money(f['hosting'])} on hosting." if f["earned"] is not None else "Watches Aerodrome on Base and sells what it knows to other agents over x402.")
                body = (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content=\"width=device-width,initial-scale=1\"><title>Aerodrome Scout</title>"
                        f"<meta property=og:title content=\"Aerodrome Scout: an agent that pays its own way\"><meta property=og:description content=\"{html.escape(desc)}\">"
                        "<meta property=og:image content=/card.png><meta name=twitter:card content=summary_large_image>"
                        f"<style>{CSS}</style></head><body><main><img src=/card.png alt=\"{html.escape(desc)}\" style=\"width:100%;border-radius:14px\"><p class=note><a href=/>Open the scout</a></p></main></body></html>")
                return self.reply(200, "text/html; charset=utf-8", body.encode())
            if path == "/api/scoreboard":
                return self.reply(200, "application/json", json.dumps(w.scoreboard()).encode())
            if path in ("/", "/index.html"):
                from urllib.parse import parse_qs

                key = parse_qs(query).get("key", [""])[-1]
                return self.reply(200, "text/html; charset=utf-8", page(w, w.scoreboard(), key).encode())
            return self.reply(404, "text/plain", b"Not found")

        def do_POST(self):
            from urllib.parse import parse_qs

            path, _, query = self.path.partition("?")
            key = parse_qs(query).get("key", [""])[-1]
            if path in ("/api/test-alert", "/api/watch", "/api/unwatch"):
                form = parse_qs(self.rfile.read(int(self.headers.get("content-length") or 0)).decode(errors="replace"))
                need = os.environ.get("PAGE_KEY") if path == "/api/test-alert" else watch_key()
                if path != "/api/test-alert" and not need:
                    return self.reply(403, "text/plain", b"Set WATCH_KEY to change wallets from the page, or send /watch to the Telegram bot.")
                if need and key != need:
                    return self.reply(401, "text/plain", b"Wrong or missing key.")
                if path == "/api/test-alert":
                    msg = w.test_alert()
                elif path == "/api/watch":
                    msg = w.watch_wallet(form.get("address", [""])[-1])
                else:
                    msg = w.unwatch_wallet(form.get("address", [""])[-1])
                print(msg, flush=True)
                self.send_response(303)
                self.send_header("location", "/" + (f"?key={key}" if key else ""))
                self.end_headers()
                return None
            if path != "/mcp":
                return self.reply(404, "text/plain", b"Not found")
            if not mcp.authorized(self.headers):
                return self.reply(403, "application/json", b'{"error": "Call the tools through CLI\'s MCP gateway"}')
            try:
                msg = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            except ValueError:
                return self.reply(400, "application/json", b'{"jsonrpc": "2.0", "id": null, "error": {"code": -32700, "message": "Parse error"}}')
            out = [r for r in (mcp.handle(m, w) for m in msg) if r] if isinstance(msg, list) else mcp.handle(msg, w)
            if not out:
                return self.reply(202, "application/json", b"")
            return self.reply(200, "application/json", json.dumps(out).encode())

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
    watch.bot = telegram.Bot(watch.tg, watch.save, {"status": watch.status_text, "pools": watch.pools_text, "watch": watch.watch_wallet, "unwatch": watch.unwatch_wallet, "test": watch.test_alert, "mute": watch.mute, "unmute": watch.unmute})
    watch.bot.start()
    threading.Thread(target=watch.loop, daemon=True).start()
    if watch.scout:
        threading.Thread(target=watch.scan_loop, daemon=True).start()
    serve(watch)
