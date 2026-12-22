"""Treasury Watch: keeps an eye on a team's Safes (or any wallets) on Base.

Balances in dollars and the runway they buy, every large transfer in or out, and any change to a
Safe's signers or threshold, the moment it happens. Read-only: it never holds a key.

  SAFES               Safe (or wallet) addresses, comma-separated
  TOKENS              extra token addresses to count (USDC, WETH, cbBTC, AERO, EURC, USDbC, DAI… are counted already)
  MONTHLY_BURN_USD    what the team spends a month, for the runway (optional)
  LARGE_TRANSFER_USD  alert on transfers at least this big (default 10,000)
  SUMMARY_HOUR_UTC    send a daily summary at this hour (optional, 0–23)
  CHECK_EVERY_MINUTES default 5
"""
from __future__ import annotations

import html
import os
import threading
import time

import kit_chain as chain
import kit_notify as notify
from kit_web import Agent, ago, table, usd

TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
DEFAULT_TOKENS = list(chain.KNOWN)
_lock = threading.Lock()
STATE: dict = {"safes": {}, "lastBlock": None, "transfers": [], "summaryDay": None}


def safes() -> list[str]:
    return [s.strip() for s in (os.environ.get("SAFES") or "").split(",") if chain.is_address(s.strip())]


def token_list() -> list[str]:
    extra = [t.strip().lower() for t in (os.environ.get("TOKENS") or "").split(",") if chain.is_address(t.strip())]
    return list(dict.fromkeys(DEFAULT_TOKENS + extra))


def read_safe(address: str) -> dict:
    """Balances (in dollars), and the Safe's signers and threshold when it is one."""
    toks = token_list()
    got = chain.multiread(
        [(t, "balanceOf(address)", ["uint256"], (address,)) for t in toks]
        + [(address, "getOwners()", ["address[]"], ()), (address, "getThreshold()", ["uint256"], ()), (address, "VERSION()", ["string"], ())]
    )
    meta = chain.tokens(toks)
    px = chain.prices(toks + [chain.KNOWN_WETH])
    holdings = []
    for t, r in zip(toks, got[: len(toks)]):
        if not r or r[0] == 0:
            continue
        sym, dec = meta[t]
        amount = r[0] / 10**dec
        holdings.append({"token": t, "symbol": sym, "amount": amount, "usd": amount * px[t] if t in px else None})
    eth = chain.eth_balance(address) / 1e18
    if eth > 0:
        holdings.append({"token": "ETH", "symbol": "ETH", "amount": eth, "usd": eth * px.get(chain.KNOWN_WETH, 0) or None})
    owners, threshold, version = got[len(toks)], got[len(toks) + 1], got[len(toks) + 2]
    holdings.sort(key=lambda h: -(h["usd"] or 0))
    return {
        "address": address, "holdings": holdings, "totalUsd": sum(h["usd"] or 0 for h in holdings),
        "isSafe": bool(owners and threshold), "owners": [o.lower() for o in owners[0]] if owners else [], "threshold": threshold[0] if threshold else None,
        "version": version[0] if version else None,
    }


def runway_months(total: float) -> float | None:
    burn = float(os.environ.get("MONTHLY_BURN_USD") or 0)
    return total / burn if burn > 0 else None


def transfers(addrs: list[str], start: int, end: int) -> list[dict]:
    """ERC-20 transfers into or out of the watched addresses (counted tokens only)."""
    toks = token_list()
    words = [chain.topic_address(a) for a in addrs]
    logs = chain.logs(toks, [TRANSFER, words], start, end) + chain.logs(toks, [TRANSFER, None, words], start, end)
    meta = chain.tokens(toks)
    px = chain.prices(toks)
    seen, out = set(), []
    watched = {a.lower() for a in addrs}
    for l in logs:
        key = (l["transactionHash"], l["logIndex"])
        if key in seen:
            continue
        seen.add(key)
        token = l["address"].lower()
        sym, dec = meta.get(token, (token[:6], 18))
        amount = int(l["data"], 16) / 10**dec
        frm, to = "0x" + l["topics"][1][-40:], "0x" + l["topics"][2][-40:]
        out.append({"token": token, "symbol": sym, "amount": amount, "usd": amount * px[token] if token in px else None, "from": frm, "to": to,
                    "direction": "out" if frm.lower() in watched else "in", "safe": frm if frm.lower() in watched else to, "tx": l["transactionHash"], "block": int(l["blockNumber"], 16)})
    return out


def check() -> list[str]:
    sent = []
    addrs = safes()
    if not addrs:
        return sent
    head = chain.block_number()
    with _lock:
        old = dict(STATE["safes"])
        start = (STATE["lastBlock"] or head - 1800) + 1
    new = {a.lower(): read_safe(a) for a in addrs}
    big = float(os.environ.get("LARGE_TRANSFER_USD") or 10_000)
    moves = transfers(addrs, start, head) if start <= head else []
    for m in moves:
        if m["usd"] is not None and m["usd"] >= big:
            verb = "sent" if m["direction"] == "out" else "received"
            other = m["to"] if m["direction"] == "out" else m["from"]
            text = f"Large transfer: {chain.short(m['safe'])} {verb} {m['amount']:,.2f} {m['symbol']} ({usd(m['usd'])}) {'to' if verb == 'sent' else 'from'} {chain.short(other)}."
            notify.send(text, [[{"text": "View on Basescan", "url": f"{chain.explorer()}/tx/{m['tx']}"}]], kind="transfer")
            sent.append(text)
    for k, s in new.items():
        was = old.get(k)
        if not was or not s["isSafe"]:
            continue
        added, removed = set(s["owners"]) - set(was["owners"]), set(was["owners"]) - set(s["owners"])
        if added or removed or s["threshold"] != was["threshold"]:
            parts = [f"added {', '.join(chain.short(a) for a in added)}" if added else "", f"removed {', '.join(chain.short(a) for a in removed)}" if removed else "",
                     f"threshold {was['threshold']} → {s['threshold']}" if s["threshold"] != was["threshold"] else ""]
            text = f"Signers changed on {chain.short(s['address'])}: {'; '.join(p for p in parts if p)}. Now {s['threshold']} of {len(s['owners'])}. If nobody on the team did this, act now."
            notify.send(text, [[{"text": "Open the Safe", "url": f"https://app.safe.global/home?safe=base:{s['address']}"}]], kind="signers")
            sent.append(text)
    hour = os.environ.get("SUMMARY_HOUR_UTC")
    day = time.strftime("%Y-%m-%d", time.gmtime())
    if hour not in (None, "") and time.gmtime().tm_hour == int(hour) and STATE.get("summaryDay") != day:
        total = sum(s["totalUsd"] for s in new.values())
        months = runway_months(total)
        notify.send(f"Treasury: {usd(total)} across {len(new)} wallet{'s' if len(new) != 1 else ''}" + (f", about {months:.1f} months of runway." if months else "."), kind="summary")
        STATE["summaryDay"] = day
    with _lock:
        STATE["safes"], STATE["lastBlock"] = new, head
        STATE["transfers"] = (sorted(moves, key=lambda m: -m["block"]) + STATE["transfers"])[:40]
    return sent


# ------------------------------------------------------------------ the agent
agent = Agent("Treasury Watch", "Watches a team's Safes on Base: balances, runway, large transfers and signer changes. Read-only.", "Built for Base · Safe")


def api_treasury(path: str, query: dict):
    addr = path.rsplit("/", 1)[-1]
    if not chain.is_address(addr):
        return 400, {"error": "Use /api/treasury/0x… with a Base address"}
    s = read_safe(addr)
    return 200, {**s, "runwayMonths": runway_months(s["totalUsd"])}


agent.get("/api/treasury/*", api_treasury, paid="/api/treasury/0x… : a Safe or wallet's balances in dollars, its signers and threshold")
agent.tool("treasury", "A Base Safe or wallet's holdings in dollars, its signers and threshold.", {"address": {"type": "string"}}, ["address"],
           lambda address: api_treasury("/" + address, {})[1])


def page() -> str:
    with _lock:
        rows = list(STATE["safes"].values())
        moves = STATE["transfers"][:12]
    if not safes():
        return agent.shell("<p class=empty>Add SAFES (Safe or wallet addresses on Base, comma-separated) in Variables to start watching.</p>")
    total = sum(r["totalUsd"] for r in rows)
    months = runway_months(total)
    span = "" if months is None else f", about <b class=e>{months:.1f} months</b> of runway" if months >= 0.1 else ", <b class=c>under a month</b> of runway"
    head = f"<p class=lede>{usd(total)} across {len(rows)} wallet{'s' if len(rows) != 1 else ''}{span}.</p>"
    blocks = []
    for r in rows:
        signers = f"{r['threshold']} of {len(r['owners'])} signers · Safe {html.escape(r['version'] or '')}" if r["isSafe"] else "a wallet (not a Safe)"
        hold = table(["Token", "Amount", "Value"], [[html.escape(h["symbol"]), f"{h['amount']:,.4f}", usd(h["usd"])] for h in r["holdings"][:10]], {1, 2}) if r["holdings"] else "<p class=empty>No balances in the counted tokens.</p>"
        blocks.append(f"<section><h2><a href='https://app.safe.global/home?safe=base:{r['address']}'>{chain.short(r['address'])}</a> · {usd(r['totalUsd'])} · {signers}</h2>{hold}</section>")
    mv = [[f"block {m['block']:,}", "out" if m["direction"] == "out" else "in", f"{m['amount']:,.2f} {html.escape(m['symbol'])}", usd(m["usd"]), f"<a href='{chain.explorer()}/tx/{m['tx']}'>tx</a>"] for m in moves]
    return agent.shell(
        head + "".join(blocks)
        + f"<section><h2>Recent transfers</h2>{table(['When', 'Way', 'Amount', 'Value', ''], mv, {2, 3}) if mv else '<p class=empty>No transfers in the counted tokens since it started watching.</p>'}</section>"
        + f"<section><h2>Live</h2>{agent.feed_html()}</section>"
    )


if __name__ == "__main__":
    agent.every(chain.setting("CHECK_EVERY_MINUTES", 5), check)
    agent.serve(page)
