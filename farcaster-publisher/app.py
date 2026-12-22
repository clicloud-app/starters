"""Farcaster Publisher: puts your agents where Base's users are, on Farcaster (and Telegram).

Three ways in:
  - Other agents POST /publish with a secret: {"text": "…", "embeds": ["https://…"], "channel": "base"}
  - It relays new alerts from your other agents' live feeds (any CLI starter's /api/live, the Aerodrome
    Scout's included): set RELAY_FROM to their URLs.
  - A daily Base digest: ETH, AERO and cbBTC prices and moves, and gas, at DIGEST_HOUR_UTC.

Casts go out through Neynar. Without NEYNAR_API_KEY and NEYNAR_SIGNER_UUID it runs as a dry run: the page
shows exactly what it would have cast.

  NEYNAR_API_KEY, NEYNAR_SIGNER_UUID   an approved signer made with that key
  FARCASTER_CHANNEL   the default channel (for example "base"); optional
  PUBLISH_SECRET      secret other agents send as Authorization: Bearer <PUBLISH_SECRET>
  RELAY_FROM          other agents' URLs, comma-separated (it reads <url>/api/live)
  RELAY_KINDS         which alert kinds to relay (default: all; for example "danger,warn,transfer")
  DIGEST_HOUR_UTC     post the daily digest at this hour (optional)
  MAX_CASTS_PER_HOUR  default 10
  ALSO_TELEGRAM=1     send everything to Telegram too (TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID)
"""
from __future__ import annotations

import hashlib
import html
import os
import threading
import time

import requests

import kit_chain as chain
import kit_notify as notify
from kit_web import Agent, ago

_lock = threading.Lock()
STATE: dict = {"casts": [], "seen": {}, "relayed": {}, "digestDay": None}
DIGEST = [("ETH", chain.KNOWN_WETH), ("AERO", "0x3f5bF3EdAc59d650D8fDf9657a71F2f904A3a4Ee"), ("cbBTC", "0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf")]


def per_hour() -> int:
    return int(os.environ.get("MAX_CASTS_PER_HOUR") or 10)


def publish(text: str, embeds: list[str] | None = None, channel: str | None = None, source: str = "api") -> dict:
    """Cast once (deduplicated for a day, capped per hour) and keep it for the page."""
    text = (text or "").strip()
    if not text:
        return {"error": "text is empty"}
    key = hashlib.sha256(text.encode()).hexdigest()
    now = time.time()
    with _lock:
        if now - STATE["seen"].get(key, 0) < 86_400:
            return {"skipped": "already cast in the last day"}
        recent = [c for c in STATE["casts"] if now - c["at"] < 3600 and not c.get("result", {}).get("error")]
        if len(recent) >= per_hour():
            return {"skipped": f"the hourly cap of {per_hour()} casts is reached"}
        STATE["seen"][key] = now
    result = notify.cast_text(text, embeds, channel)
    if os.environ.get("ALSO_TELEGRAM") == "1":
        tg = notify.send(text, cast=False, kind=source)
        result["telegram"] = "Telegram" in tg["sent"]
    entry = {"at": now, "text": notify.fit(text), "source": source, "result": result}
    with _lock:
        STATE["casts"] = ([entry] + STATE["casts"])[:60]
    return result


# ------------------------------------------------------------------ relaying other agents
def relay() -> int:
    """Cast new items from other agents' live feeds."""
    kinds = {k.strip() for k in (os.environ.get("RELAY_KINDS") or "").split(",") if k.strip()}
    n = 0
    for url in [u.strip().rstrip("/") for u in (os.environ.get("RELAY_FROM") or "").split(",") if u.strip()]:
        feed = None
        for path in ("/api/live", "/live"):  # /live where /api/* is paid (the API Storefront)
            try:
                r = requests.get(url + path, timeout=15)
                if r.status_code == 200:
                    feed = r.json().get("feed") or []
                    break
            except (requests.RequestException, ValueError):
                continue
        if feed is None:
            continue
        with _lock:
            since = STATE["relayed"].get(url)
            STATE["relayed"][url] = max([since or 0] + [float(f.get("at") or 0) for f in feed])
        if since is None:
            continue  # first look: start from now, don't replay history
        for f in sorted(feed, key=lambda f: f.get("at") or 0):
            if (f.get("at") or 0) <= since or f.get("paid") or (kinds and f.get("kind") not in kinds):
                continue
            r = publish(f["text"], source=url.split("//")[-1].split(".")[0])
            n += 1 if r.get("hash") or r.get("dryRun") else 0
    return n


# ------------------------------------------------------------------ the daily digest
def digest_text() -> str:
    addrs = [a for _, a in DIGEST]
    px = chain.prices(addrs)
    try:
        ch = requests.get("https://coins.llama.fi/percentage/" + ",".join(f"base:{a}" for a in addrs), params={"period": "24h"}, timeout=15).json().get("coins", {})
    except (requests.RequestException, ValueError):
        ch = {}
    parts = []
    for name, a in DIGEST:
        p = px.get(a.lower())
        if p is None:
            continue
        move = next((v for k, v in ch.items() if k.lower() == f"base:{a.lower()}"), None)
        price = f"${p:,.0f}" if p >= 100 else f"${p:,.4f}" if p < 1 else f"${p:,.2f}"
        parts.append(f"{name} {price}" + ("" if move is None else " (flat)" if abs(move) < 0.05 else f" ({move:+.1f}%)"))
    try:
        gwei = int(chain.rpc("eth_gasPrice", []), 16) / 1e9
        parts.append(f"gas {gwei:.4f} gwei")
    except chain.RpcError:
        pass
    return "Base today: " + " · ".join(parts)


def tick() -> None:
    relay()
    hour = os.environ.get("DIGEST_HOUR_UTC")
    day = time.strftime("%Y-%m-%d", time.gmtime())
    if hour not in (None, "") and time.gmtime().tm_hour == int(hour) and STATE["digestDay"] != day:
        STATE["digestDay"] = day
        publish(digest_text(), source="digest")


# ------------------------------------------------------------------ the agent
agent = Agent("Farcaster Publisher", "Posts your Base agents' alerts and a daily Base digest to Farcaster.", "Built for Base · Farcaster")


def api_publish(body: dict, headers):
    secret = os.environ.get("PUBLISH_SECRET")
    if not secret:
        return 403, {"error": "Set PUBLISH_SECRET to accept posts"}
    if headers.get("authorization") != f"Bearer {secret}":
        return 401, {"error": "Send Authorization: Bearer <PUBLISH_SECRET>"}
    embeds = [e for e in (body.get("embeds") or []) if isinstance(e, str) and e.startswith("https://")][:2]
    r = publish(str(body.get("text") or ""), embeds, body.get("channel"), source="api")
    return (400 if r.get("error") == "text is empty" else 200), r


agent.post("/publish", api_publish)
agent.get("/api/casts", lambda p, q: (200, {"casts": STATE["casts"][:30], "dryRun": not ("Farcaster" in notify.configured())}))
agent.get("/api/digest", lambda p, q: (200, {"text": digest_text()}))


def cast_url(h: str) -> str:
    return f"https://farcaster.xyz/~/conversations/{h}"


def page() -> str:
    dry = "Farcaster" not in notify.configured()
    mode = "<span class=pill>DRY RUN: shows what it would cast (add NEYNAR_API_KEY and NEYNAR_SIGNER_UUID)</span>" if dry else f"<span class=pill style='color:var(--earn)'>Casting{(' in /' + html.escape(os.environ['FARCASTER_CHANNEL'])) if os.environ.get('FARCASTER_CHANNEL') else ''}</span>"
    with _lock:
        casts = STATE["casts"][:20]
    rows = []
    for c in casts:
        r = c["result"]
        status = (f"<a href='{cast_url(r['hash'])}'>cast</a>" if r.get("hash") else "<span class=warn>dry run</span>" if r.get("dryRun") else f"<span class=bad>{html.escape(str(r.get('error') or r.get('skipped')))}</span>")
        rows.append(f"<li><time>{ago(c['at'])}</time><span>{html.escape(c['text'])}<small>{html.escape(c['source'])} · {status}</small></span></li>")
    relays = [u.strip() for u in (os.environ.get("RELAY_FROM") or "").split(",") if u.strip()]
    how = (
        "<section><h2>Post from another agent</h2><p class=note><code>curl -X POST $URL/publish -H 'authorization: Bearer $PUBLISH_SECRET' -H 'content-type: application/json' -d '{\"text\":\"gm Base\"}'</code></p>"
        + (f"<p class=note>Relaying new alerts from {', '.join(html.escape(u) for u in relays)}.</p>" if relays else "<p class=note>Set RELAY_FROM to other agents' URLs to cast their alerts.</p>") + "</section>"
    )
    try:
        preview = f"<p class=note>Today's digest would read: “{html.escape(digest_text())}”</p>"
    except Exception:  # noqa: BLE001
        preview = ""
    return agent.shell(f"<p>{mode}</p>{preview}<section><h2>Casts</h2><ul class=feed>{''.join(rows) or '<li class=empty>Nothing cast yet.</li>'}</ul></section>{how}")


if __name__ == "__main__":
    agent.every(chain.setting("CHECK_EVERY_MINUTES", 2), tick)
    agent.serve(page)
