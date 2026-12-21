"""What changed since the last look, and what to say about it. No network here: chain.py reads the
positions and notify.py sends the messages, so this part is easy to test and to change.

A snapshot is a plain dict, keyed by "<wallet>:<pool>:<position id>", so it can be saved as JSON
between restarts.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone


def short(addr: str) -> str:
    return f"{addr[:6]}…{addr[-4:]}" if len(addr) > 12 else addr


def usd(x: float | None) -> str:
    if x is None:
        return "?"
    return f"${x:,.2f}" if abs(x) < 100_000 else f"${x:,.0f}"


def snapshot(wallet: str, positions) -> dict:
    """Plain-dict view of one wallet's Sugar positions (sugar.position.Position)."""
    out = {}
    for p in positions:
        pool = p.pool
        t0, t1 = pool.token0, pool.token1
        p0 = _price(pool.reserve0)
        p1 = _price(pool.reserve1)
        a0 = (p.amount_token0 + p.staked_token0) / 10**t0.decimals
        a1 = (p.amount_token1 + p.staked_token1) / 10**t1.decimals
        fees0 = p.unstaked_earned0 / 10**t0.decimals
        fees1 = p.unstaked_earned1 / 10**t1.decimals
        em_token = pool.emissions_token
        em = p.emissions_earned / 10**em_token.decimals if em_token else 0.0
        em_price = _price(pool.emissions) if pool.emissions else None
        out[f"{wallet.lower()}:{pool.lp.lower()}:{p.id}"] = {
            "wallet": wallet,
            "pool": pool.lp,
            "symbol": pool.symbol,
            "id": p.id,
            "cl": bool(pool.is_cl),
            "in_range": bool(p.is_in_range) if pool.is_cl else None,
            "tick": pool.tick if pool.is_cl else None,
            "tick_lower": p.tick_lower if pool.is_cl else None,
            "tick_upper": p.tick_upper if pool.is_cl else None,
            "staked": p.staked > 0,
            "value_usd": _sum(a0 * p0 if p0 is not None else None, a1 * p1 if p1 is not None else None),
            "fees_usd": _sum(fees0 * p0 if p0 is not None else None, fees1 * p1 if p1 is not None else None),
            "emissions": em,
            "emissions_symbol": em_token.symbol if em_token else "",
            "emissions_usd": em * em_price if em_price is not None else None,
            "apr": _apr(pool),
        }
    return out


def _price(amount) -> float | None:
    try:
        return float(amount.price.price)
    except Exception:  # noqa: BLE001 - a missing price shows as "?" rather than stopping the watch
        return None


def _apr(pool) -> float | None:
    try:
        return float(pool.apr)
    except Exception:  # noqa: BLE001
        return None


def _sum(*xs: float | None) -> float | None:
    if any(x is None for x in xs):
        return None
    return sum(xs)  # type: ignore[arg-type]


EDGE_PCT = float(os.environ.get("EDGE_ALERT_PCT") or 0.3)


def num(x: float | None) -> str:
    """A price, with as many digits as it needs."""
    if x is None:
        return "?"
    if abs(x) >= 1000:
        return f"{x:,.0f}"
    if abs(x) >= 1:
        return f"{x:,.2f}"
    return f"{x:.4g}"


def duration(seconds: float) -> str:
    m = int(max(0, seconds) // 60)
    if m < 60:
        return f"{m}m"
    h, m = divmod(m, 60)
    return f"{h}h {m}m" if h < 24 else f"{h // 24}d {h % 24}h"


def name_of(p: dict) -> str:
    return f"{p['symbol']} #{p['id']}" if p["cl"] else p["symbol"]


def range_text(p: dict) -> str:
    """'price 1,519 USDC per WETH, range 1,502–1,555' when the position has prices."""
    if p.get("price") is None:
        return ""
    unit = f" {p['token1']} per {p['token0']}" if p.get("token0") else ""
    return f"price {num(p['price'])}{unit}, range {num(p.get('price_lower'))}–{num(p.get('price_upper'))}"


def earned_text(p: dict) -> str:
    if p.get("staked"):
        return f"{p['emissions']:,.2f} {p['emissions_symbol'] or 'AERO'} ({usd(p.get('emissions_usd'))}) unclaimed"
    return f"{usd(p.get('fees_usd'))} in fees unclaimed"


def suggest_range(p: dict) -> dict | None:
    """A fresh range for a position that's out of range: the same width, centred on today's price.
    Read-only: it's a suggestion, the owner opens Aerodrome and signs it themselves."""
    lo, hi, price = p.get("price_lower"), p.get("price_upper"), p.get("price")
    if not (p.get("cl") and lo and hi and price and hi > lo):
        return None
    half = (hi / lo) ** 0.5
    return {"lower": price / half, "upper": price * half, "width_pct": (hi / lo - 1) * 100}


def fix_text(p: dict) -> str:
    s = suggest_range(p)
    if not s:
        return ""
    apr = f", where this pool pays about {p['apr']:,.0f}% APR" if p.get("apr") else ""
    return f"To earn again: a range of {num(s['lower'])}–{num(s['upper'])} (the same {s['width_pct']:.1f}% width around today's price){apr}."


def carry(prev: dict, now: dict, at: float) -> dict:
    """Adds what one snapshot can't know by itself: since when a position has been out of range, and
    whether it's close to an edge. Changes `now` in place and returns it."""
    for key, p in now.items():
        was = prev.get(key) or {}
        if p.get("cl") and p.get("in_range") is False:
            p["out_since"] = was.get("out_since") if was.get("in_range") is False and was.get("out_since") else at
        else:
            p["out_since"] = None
        p["near_edge"] = bool(p.get("in_range") and p.get("edge_pct") is not None and p["edge_pct"] <= EDGE_PCT)
    return now


def changes(prev: dict, now: dict, emissions_alert_usd: float | None = None, at: float | None = None) -> list[str]:
    """Alerts worth sending: getting close to an edge, range changes, positions opened or closed,
    emissions over a threshold."""
    at = time.time() if at is None else at
    msgs: list[str] = []
    for key, p in now.items():
        was = prev.get(key)
        name, who = name_of(p), short(p["wallet"])
        where = range_text(p)
        if was is None:
            if prev:  # the first look isn't news
                state = "" if not p["cl"] else (", in range" if p["in_range"] else ", out of range")
                msgs.append(f"New position: {name} ({who}), worth {usd(p['value_usd'])}{state}{f' ({where})' if where else ''}.")
            continue
        earns = "AERO" if p.get("staked") else "fees"
        if p.get("near_edge") and not was.get("near_edge") and was.get("in_range") is not False:
            msgs.append(f"Close to the edge: {name} ({who}) is {p['edge_pct']:.2f}% from the {p['edge_side']} of its range ({where}). It stops earning {earns} if the price moves past it.")
        if p["cl"] and was.get("in_range") is True and p["in_range"] is False:
            side = "above" if (p["tick"] or 0) >= (p["tick_upper"] or 0) else "below"
            fix = fix_text(p)
            msgs.append(f"Out of range: {name} ({who}). The price moved {side} your range{f' ({where})' if where else ''}, so it isn't earning {earns}. So far: {earned_text(p)}.{' ' + fix if fix else ''}")
        if p["cl"] and was.get("in_range") is False and p["in_range"] is True:
            gone = f" after {duration(at - was['out_since'])} out" if was.get("out_since") else ""
            msgs.append(f"Back in range: {name} ({who}){gone}. It's earning {earns} again{f' ({where})' if where else ''}.")
        if emissions_alert_usd and p["emissions_usd"] is not None:
            before = was.get("emissions_usd") or 0
            if before < emissions_alert_usd <= p["emissions_usd"]:
                msgs.append(f"Emissions to claim: {name} ({who}) has {p['emissions']:,.2f} {p['emissions_symbol']} ({usd(p['emissions_usd'])}) unclaimed.")
    for key, was in prev.items():
        if key not in now:
            msgs.append(f"Position closed or moved: {name_of(was)} ({short(was['wallet'])}).")
    return msgs


def _line(p: dict, at: float) -> str:
    if not p["cl"]:
        state = ""
    elif p["in_range"]:
        state = " · in range" + (f", {p['edge_pct']:.2f}% from the {p['edge_side']}" if p.get("edge_pct") is not None else "")
    else:
        state = " · OUT OF RANGE" + (f" for {duration(at - p['out_since'])}" if p.get("out_since") else "")
    apr = f" · APR {p['apr']:.1f}%" if p.get("apr") is not None else ""
    where = range_text(p)
    return f"• {name_of(p)}{' (staked)' if p.get('staked') else ''}: {usd(p['value_usd'])}{state}{apr}{f' · {where}' if where else ''} · {earned_text(p)}"


def _totals(now: dict) -> str:
    total = sum(p["value_usd"] or 0 for p in now.values())
    unclaimed = sum((p.get("fees_usd") or 0) + (p.get("emissions_usd") or 0) for p in now.values())
    return f"Total {usd(total)}, unclaimed {usd(unclaimed)}."


def status(now: dict, wallets: int, at: float | None = None) -> str:
    """The positions right now: the first message after setup, and the reply to /status."""
    at = time.time() if at is None else at
    if not now:
        return f"Watching {wallets} wallet{'s' if wallets != 1 else ''}: no Aerodrome positions found yet. New ones show up within a check."
    lines = [f"Watching {len(now)} Aerodrome position{'s' if len(now) != 1 else ''} across {wallets} wallet{'s' if wallets != 1 else ''}:"]
    lines += [_line(p, at) for p in sorted(now.values(), key=lambda p: -(p["value_usd"] or 0))]
    lines.append(_totals(now))
    return "\n".join(lines)


def summary(now: dict, when: datetime | None = None) -> str:
    """The daily message: every position, its value, its range, and what's unclaimed."""
    when = when or datetime.now(timezone.utc)
    if not now:
        return f"Aerodrome summary, {when:%b %d}: no positions found for the watched wallets."
    at = when.timestamp()
    lines = [f"Aerodrome summary, {when:%b %d}"]
    lines += [_line(p, at) for p in sorted(now.values(), key=lambda p: -(p["value_usd"] or 0))]
    lines.append(_totals(now))
    return "\n".join(lines)
