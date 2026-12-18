"""What changed since the last look, and what to say about it. No network here: chain.py reads the
positions and notify.py sends the messages, so this part is easy to test and to change.

A snapshot is a plain dict, keyed by "<wallet>:<pool>:<position id>", so it can be saved as JSON
between restarts.
"""
from __future__ import annotations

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


def changes(prev: dict, now: dict, emissions_alert_usd: float | None = None) -> list[str]:
    """Alerts worth sending: range changes, positions opened or closed, emissions over a threshold."""
    msgs: list[str] = []
    for key, p in now.items():
        was = prev.get(key)
        name = f"{p['symbol']} #{p['id']}" if p["cl"] else p["symbol"]
        who = short(p["wallet"])
        if was is None:
            if prev:  # the first look isn't news
                msgs.append(f"New position: {name} ({who}), worth {usd(p['value_usd'])}.")
            continue
        if p["cl"] and was.get("in_range") is True and p["in_range"] is False:
            side = "above" if (p["tick"] or 0) >= (p["tick_upper"] or 0) else "below"
            msgs.append(f"Out of range: {name} ({who}). The price moved {side} your range, so it isn't earning fees.")
        if p["cl"] and was.get("in_range") is False and p["in_range"] is True:
            msgs.append(f"Back in range: {name} ({who}). It's earning fees again.")
        if emissions_alert_usd and p["emissions_usd"] is not None:
            before = was.get("emissions_usd") or 0
            if before < emissions_alert_usd <= p["emissions_usd"]:
                msgs.append(f"Emissions to claim: {name} ({who}) has {p['emissions']:,.2f} {p['emissions_symbol']} ({usd(p['emissions_usd'])}) unclaimed.")
    for key, was in prev.items():
        if key not in now:
            name = f"{was['symbol']} #{was['id']}" if was["cl"] else was["symbol"]
            msgs.append(f"Position closed or moved: {name} ({short(was['wallet'])}).")
    return msgs


def summary(now: dict, when: datetime | None = None) -> str:
    """The daily message: every position, its value, whether it's in range, and what's unclaimed."""
    when = when or datetime.now(timezone.utc)
    if not now:
        return f"Aerodrome summary, {when:%b %d}: no positions found for the watched wallets."
    lines = [f"Aerodrome summary, {when:%b %d}"]
    total = fees = ems = 0.0
    for p in sorted(now.values(), key=lambda p: -(p["value_usd"] or 0)):
        name = f"{p['symbol']} #{p['id']}" if p["cl"] else p["symbol"]
        state = "" if not p["cl"] else (" · in range" if p["in_range"] else " · OUT OF RANGE")
        apr = f" · APR {p['apr']:.1f}%" if p["apr"] is not None else ""
        lines.append(f"• {name}: {usd(p['value_usd'])}{state}{apr}, unclaimed {usd(p['fees_usd'])} fees + {p['emissions']:,.2f} {p['emissions_symbol']}")
        total += p["value_usd"] or 0
        fees += p["fees_usd"] or 0
        ems += p["emissions_usd"] or 0
    lines.append(f"Total {usd(total)}, unclaimed {usd(fees + ems)}.")
    return "\n".join(lines)
