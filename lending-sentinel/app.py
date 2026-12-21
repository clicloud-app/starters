"""Lending Sentinel: watches borrow positions on Morpho and Moonwell (Base) and warns before liquidation.

For each watched wallet it reads every Morpho Blue market it borrows in and its Moonwell account,
straight from the contracts: collateral, debt, the health factor, how far the collateral price can fall
before liquidation, and the market's borrow rate. It alerts when a position gets close to liquidation
and when borrow rates jump, with a link to repay or add collateral. Read-only: it never holds a key.

  WALLETS            Base addresses to watch, comma-separated
  WARN_HF            alert below this health factor (default 1.25)
  DANGER_HF          urgent alert below this (default 1.1)
  RATE_JUMP_PTS      alert when a borrow rate moves this many points (default 3)
  CHECK_EVERY_MINUTES  default 5
  RPC_URL            optional, recommended: your Base RPC
  Alerts: TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID, DISCORD_WEBHOOK_URL, NEYNAR_API_KEY + NEYNAR_SIGNER_UUID
"""
from __future__ import annotations

import html
import math
import os
import threading
import time

import requests

import kit_chain as chain
import kit_notify as notify
from kit_web import Agent, ago, table, usd

MORPHO = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"
MOONWELL = "0xfBb21d0380beE3312B33c4353c8936a0F13EF26C"  # Comptroller (Unitroller)
YEAR = 365 * 86400
MARKET_T = ["uint128", "uint128", "uint128", "uint128", "uint128", "uint128"]
PARAMS_T = ["address", "address", "address", "address", "uint256"]
_lock = threading.Lock()
STATE: dict = {"positions": {}, "checked": None, "rates": {}}


def wallets() -> list[str]:
    return [w.strip() for w in (os.environ.get("WALLETS") or "").split(",") if chain.is_address(w.strip())]


def limits() -> tuple[float, float, float]:
    return chain.setting("WARN_HF", 1.25), chain.setting("DANGER_HF", 1.1), chain.setting("RATE_JUMP_PTS", 3)


# ------------------------------------------------------------------ Morpho Blue
def morpho_markets(wallet: str) -> list[str]:
    """The Morpho markets a wallet has a position in (Morpho's public API), as 0x ids."""
    r = requests.get(f"https://api.morpho.org/v0/blue/users/{wallet}/positions", params={"chain_ids": 8453, "active_only": "true", "limit": 100}, timeout=20)
    r.raise_for_status()
    return [row["market_id"] for row in r.json().get("data", []) if int(row.get("borrow_shares") or 0) > 0 or int(row.get("collateral_assets") or 0) > 0]


def to_assets_up(shares: int, total_assets: int, total_shares: int) -> int:
    """Morpho's SharesMathLib.toAssetsUp (virtual shares 1e6, virtual assets 1)."""
    a, b = shares * (total_assets + 1), total_shares + 10**6
    return (a + b - 1) // b


def health(collateral: int, price: int, lltv: int, borrowed: int) -> float | None:
    """Morpho: max borrow = collateral × oracle price ÷ 1e36 × LLTV; health = max borrow ÷ borrowed."""
    if borrowed == 0:
        return None
    return (collateral * price / 1e36 * lltv / 1e18) / borrowed


def apy(rate_per_second: float) -> float:
    return math.expm1(rate_per_second * YEAR) * 100


def read_morpho(wallet: str, market_ids: list[str]) -> list[dict]:
    if not market_ids:
        return []
    ids = [bytes.fromhex(m[2:]) for m in market_ids]
    first = chain.multiread(
        [(MORPHO, "market(bytes32)", MARKET_T, (i,)) for i in ids]
        + [(MORPHO, "idToMarketParams(bytes32)", PARAMS_T, (i,)) for i in ids]
        + [(MORPHO, "position(bytes32,address)", ["uint256", "uint128", "uint128"], (i, wallet)) for i in ids]
    )
    n = len(ids)
    markets, params, positions = first[:n], first[n : 2 * n], first[2 * n :]
    second = chain.multiread(
        [(p[2], "price()", ["uint256"], ()) for p in params]
        + [(p[3], "borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))", ["uint256"], (tuple(p), tuple(m))) for p, m in zip(params, markets)]
    )
    toks = chain.tokens([a for p in params for a in (p[0], p[1])])
    usd_of = chain.prices([a for p in params for a in (p[0], p[1])])
    out = []
    for k, mid in enumerate(market_ids):
        m, p, pos, price, rate = markets[k], params[k], positions[k], second[k], second[n + k]
        if not (m and p and pos and price):
            continue
        loan, coll = p[0].lower(), p[1].lower()
        (ls, ld), (cs, cd) = toks[loan], toks[coll]
        borrowed = to_assets_up(pos[1], m[2], m[3])
        hf = health(pos[2], price[0], p[4], borrowed)
        # Oracle price of one whole collateral token in loan tokens, and where liquidation starts.
        px = price[0] / 1e36 * 10 ** (cd - ld)
        borrow_apy = apy(rate[0] / 1e18) if rate else None
        util = m[2] / m[0] if m[0] else 0
        out.append({
            "protocol": "Morpho", "wallet": wallet, "id": mid, "market": f"{cs}/{ls}", "url": f"https://app.morpho.org/base/market/{mid}",
            "collateral": pos[2] / 10**cd, "collateralSymbol": cs, "collateralUsd": pos[2] / 10**cd * usd_of.get(coll, 0) if coll in usd_of else None,
            "debt": borrowed / 10**ld, "debtSymbol": ls, "debtUsd": borrowed / 10**ld * usd_of.get(loan, 0) if loan in usd_of else None,
            "lltv": p[4] / 1e18, "health": hf, "price": px, "liquidationPrice": px / hf if hf else None,
            "dropToLiquidation": (1 - 1 / hf) * 100 if hf else None, "borrowApy": borrow_apy,
            "supplyApy": borrow_apy * util * (1 - m[5] / 1e18) if borrow_apy is not None else None, "utilization": util * 100,
        })
    return out


# ------------------------------------------------------------------ Moonwell
def moonwell_health(rows: list[dict]) -> float | None:
    """Compound-style: Σ collateral × collateral factor ÷ Σ borrowed, in USD."""
    debt = sum(r["debtUsd"] for r in rows)
    if debt <= 0:
        return None
    return sum(r["collateralUsd"] * r["collateralFactor"] for r in rows) / debt


def read_moonwell(wallet: str) -> list[dict]:
    assets = chain.read(MOONWELL, "getAssetsIn(address)", ["address[]"], wallet)[0]
    if not assets:
        return []
    oracle = chain.read(MOONWELL, "oracle()", ["address"])[0]
    got = chain.multiread(
        [(m, "getAccountSnapshot(address)", ["uint256", "uint256", "uint256", "uint256"], (wallet,)) for m in assets]
        + [(MOONWELL, "markets(address)", ["bool", "uint256"], (m,)) for m in assets]
        + [(oracle, "getUnderlyingPrice(address)", ["uint256"], (m,)) for m in assets]
        + [(m, "symbol()", ["string"], ()) for m in assets]
        + [(m, "borrowRatePerTimestamp()", ["uint256"], ()) for m in assets]
        + [(m, "supplyRatePerTimestamp()", ["uint256"], ()) for m in assets]
    )
    n = len(assets)
    rows = []
    for k, mt in enumerate(assets):
        snap, mk, price, sym, br, sr = (got[j * n + k] for j in range(6))
        if not (snap and mk and price) or snap[0] != 0:
            continue
        supplied = snap[1] * snap[3] / 1e18  # underlying base units
        rows.append({
            "mToken": mt, "symbol": (sym[0] if sym else "m?")[1:] if sym and sym[0].startswith("m") else (sym[0] if sym else "?"),
            # The oracle's price is USD × 1e18, scaled for the underlying's decimals: base units × price ÷ 1e36 = USD.
            "collateralUsd": supplied * price[0] / 1e36, "debtUsd": snap[2] * price[0] / 1e36, "collateralFactor": mk[1] / 1e18,
            "borrowApy": apy(br[0] / 1e18) if br else None, "supplyApy": apy(sr[0] / 1e18) if sr else None,
        })
    hf = moonwell_health(rows)
    if not any(r["debtUsd"] > 0.01 or r["collateralUsd"] > 0.01 for r in rows):
        return []
    coll, debt = sum(r["collateralUsd"] for r in rows), sum(r["debtUsd"] for r in rows)
    biggest = max(rows, key=lambda r: r["debtUsd"])
    return [{
        "protocol": "Moonwell", "wallet": wallet, "id": f"moonwell:{wallet.lower()}", "market": " + ".join(r["symbol"] for r in rows if r["collateralUsd"] > 0.01 or r["debtUsd"] > 0.01),
        "url": "https://moonwell.fi/markets", "collateralUsd": coll, "debtUsd": debt, "health": hf,
        "dropToLiquidation": (1 - 1 / hf) * 100 if hf else None, "borrowApy": biggest["borrowApy"] if debt > 0 else None, "assets": rows,
    }]


# ------------------------------------------------------------------ checking and alerting
def num(x: float) -> str:
    """Prices people can read: 40,000 / 1,476.25 / 0.0004512."""
    if x >= 1000:
        return f"{x:,.0f}"
    if x >= 1:
        return f"{x:,.2f}"
    return f"{x:.4g}"


def describe(p: dict) -> str:
    hf = f"{p['health']:.2f}" if p.get("health") else "no debt"
    drop = f", {p['dropToLiquidation']:.1f}% above liquidation" if p.get("dropToLiquidation") is not None else ""
    return f"{p['protocol']} {p['market']} ({chain.short(p['wallet'])}): health {hf}{drop}"


def check() -> list[str]:
    warn, danger, jump = limits()
    sent = []
    new: dict = {}
    for w in wallets():
        try:
            rows = read_morpho(w, morpho_markets(w))
        except requests.RequestException as e:
            rows = []
            print(f"Morpho API: {e}", flush=True)
        rows += read_moonwell(w)
        for p in rows:
            new[p["id"] + ":" + w.lower()] = p
    with _lock:
        old = STATE["positions"]
        for k, p in new.items():
            hf, was = p.get("health"), (old.get(k) or {}).get("health")
            level = "danger" if hf and hf < danger else "warn" if hf and hf < warn else "ok"
            was_level = (old.get(k) or {}).get("level", "ok")
            p["level"] = level
            if level != "ok" and (level != was_level or (hf and was and hf < was - 0.05)):
                head = "Liquidation risk" if level == "danger" else "Getting close to liquidation"
                liq = f" Liquidation at {num(p['liquidationPrice'])} {p['debtSymbol']} per {p['collateralSymbol']}." if p.get("liquidationPrice") else ""
                text = f"{head}: {describe(p)}.{liq} Repay some debt or add collateral."
                notify.send(text, [[{"text": "Open the position", "url": p["url"]}]], kind=level)
                sent.append(text)
            elif level == "ok" and was_level != "ok" and k in old:
                notify.send(f"Back to safe: {describe(p)}.", kind="ok")
            rate, was_rate = p.get("borrowApy"), (old.get(k) or {}).get("borrowApy")
            if rate is not None and was_rate is not None and abs(rate - was_rate) >= jump:
                text = f"Borrow rate {'up' if rate > was_rate else 'down'}: {p['protocol']} {p['market']} went from {was_rate:.2f}% to {rate:.2f}% a year."
                notify.send(text, [[{"text": "Open the market", "url": p["url"]}]], kind="rate")
                sent.append(text)
        STATE["positions"], STATE["checked"] = new, time.time()
    return sent


# ------------------------------------------------------------------ the agent
agent = Agent("Lending Sentinel", "Watches Morpho and Moonwell borrow positions on Base and warns before liquidation. Read-only: it never holds a key.", "Built for Base · Morpho · Moonwell")


def wallet_report(address: str) -> dict:
    rows = read_morpho(address, morpho_markets(address)) + read_moonwell(address)
    worst = min((r["health"] for r in rows if r.get("health")), default=None)
    return {"wallet": address, "lowestHealth": worst, "positions": rows, "checkedAt": int(time.time())}


def api_positions(path: str, query: dict):
    addr = path.rsplit("/", 1)[-1]
    if not chain.is_address(addr):
        return 400, {"error": "Use /api/positions/0x… with a Base address"}
    return 200, wallet_report(addr)


def api_markets(path: str, query: dict):
    ids = [i.strip() for i in (query.get("ids") or "").split(",") if i.strip().startswith("0x") and len(i.strip()) == 66]
    if not ids:
        return 400, {"error": "Pass ids=0x…(Morpho market ids, comma-separated)"}
    zero = "0x0000000000000000000000000000000000000001"
    rows = read_morpho(zero, ids)
    return 200, {"markets": [{k: r[k] for k in ("id", "market", "lltv", "borrowApy", "supplyApy", "utilization", "price", "url")} for r in rows]}


agent.get("/api/positions/*", api_positions, paid="/api/positions/0x… : a wallet's Morpho and Moonwell positions, health factors and liquidation prices")
agent.get("/api/markets", api_markets, paid="/api/markets?ids=0x… : Morpho market rates, utilization and LLTV")
agent.tool("lending_positions", "A Base wallet's Morpho and Moonwell borrow positions: health factor, liquidation price, debt, collateral and borrow APY.", {"wallet": {"type": "string"}}, ["wallet"],
           lambda wallet: wallet_report(wallet) if chain.is_address(wallet) else {"error": "wallet must be a 0x address"})
agent.tool("morpho_markets", "Morpho Blue market rates on Base: borrow and supply APY, utilization, LLTV.", {"ids": {"type": "string", "description": "Comma-separated market ids"}}, ["ids"],
           lambda ids: api_markets("", {"ids": ids})[1])


def page() -> str:
    warn, danger, _ = limits()
    with _lock:
        rows = sorted(STATE["positions"].values(), key=lambda p: p.get("health") or 99)
        checked = STATE["checked"]
    table_rows = []
    for p in rows:
        hf = p.get("health")
        cls = "bad" if hf and hf < danger else "warn" if hf and hf < warn else "ok"
        liq = f"<div class=sub>liquidation at {num(p['liquidationPrice'])} {html.escape(p['debtSymbol'])}/{html.escape(p['collateralSymbol'])}</div>" if p.get("liquidationPrice") else ""
        table_rows.append([
            f"<a href=\"{html.escape(p['url'])}\" target=_blank rel=noreferrer>{html.escape(p['protocol'])} {html.escape(p['market'])}</a><div class=sub>{chain.short(p['wallet'])}</div>",
            f"<span class={cls}>{hf:.2f}</span>{liq}" if hf else "<span class=ok>no debt</span>",
            f"{p['dropToLiquidation']:.1f}%" if p.get("dropToLiquidation") is not None else "—",
            usd(p.get("collateralUsd")), usd(p.get("debtUsd")),
            f"{p['borrowApy']:.2f}%" if p.get("borrowApy") is not None else "—",
        ])
    if not wallets():
        body = "<p class=empty>Add WALLETS (Base addresses, comma-separated) in Variables to start watching.</p>"
    elif not table_rows:
        body = f"<p class=empty>{'No Morpho or Moonwell positions found for ' + ', '.join(chain.short(w) for w in wallets()) if checked else 'Checking positions…'}</p>"
    else:
        body = table(["Position", "Health", "Price drop to liquidation", "Collateral", "Debt", "Borrow APY"], table_rows, {2, 3, 4, 5})
    return agent.shell(
        f"<section><h2>Watched positions · checked {ago(checked)}</h2>{body}<p class=note>Alerts below health {warn} and urgently below {danger}. Health is collateral × liquidation threshold ÷ debt: below 1 the position can be liquidated.</p></section>"
        f"<section><h2>Live</h2>{agent.feed_html()}</section>"
    )


if __name__ == "__main__":
    agent.every(chain.setting("CHECK_EVERY_MINUTES", 5), check)
    agent.serve(page)
