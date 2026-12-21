"""Scout mode: which Aerodrome pools are worth a look, and what changed. No network here: chain.py
reads the pools, so this is easy to test and to tune.

A pool row is a plain dict keyed by the pool's address (lower case), so it can be saved as JSON.
"""
from __future__ import annotations

import os

DAY = 24 * 60 * 60
MAX_NEWS = max(1, int(os.environ.get("POOL_NEWS_MAX") or 3))


def pool_row(pool) -> dict:
    """Plain-dict view of a Sugar LiquidityPool."""
    def safe(f, default=None):
        try:
            return f()
        except Exception:  # noqa: BLE001 - a pool Sugar can't price shows as unknown, not a crash
            return default

    emissions_day = safe(lambda: pool.emissions.amount_in_stable * DAY, 0.0) if pool.emissions else 0.0
    return {
        "address": pool.lp,
        "symbol": pool.symbol,
        "cl": bool(pool.is_cl),
        "fee": safe(lambda: float(pool.pool_fee_percentage)),
        "tvl": safe(lambda: float(pool.tvl), 0.0),
        "apr": safe(lambda: float(pool.apr), 0.0),
        "volume": safe(lambda: float(pool.volume), 0.0),
        "emissionsPerDay": emissions_day,
        "emissionsToken": pool.emissions_token.symbol if pool.emissions_token else "",
    }


SORTS = {"apr": "apr", "tvl": "tvl", "volume": "volume", "emissions": "emissionsPerDay"}


def rank(pools: dict, limit: int = 10, min_tvl: float = 50_000, sort: str = "apr") -> list[dict]:
    """The best pools by one measure, ignoring tiny ones (high APR on $500 of liquidity isn't real)."""
    key = SORTS.get(sort, "apr")
    rows = [p for p in pools.values() if (p.get("tvl") or 0) >= min_tvl]
    # By APR, pools flagged "hot" (an APR over HOT_APR, usually a short-lived spike on thin staked
    # liquidity) go after the steady ones instead of crowding the top; they're still listed.
    rows.sort(key=lambda p: (not (key == "apr" and p.get("hot")), p.get(key) or 0), reverse=True)
    return rows[: max(1, min(limit, 50))]


def pool_news(prev: dict, now: dict, min_tvl: float = 50_000) -> list[str]:
    """What's worth posting: a new pool with real liquidity, emissions switched on or off, APR doubling."""
    if not prev:
        return []
    msgs = []
    for addr, p in now.items():
        if (p.get("tvl") or 0) < min_tvl:
            continue
        was = prev.get(addr)
        if was is None:
            msgs.append(f"New pool: {p['symbol']} with ${p['tvl']:,.0f} of liquidity, APR {p['apr']:.1f}%.")
            continue
        if (was.get("emissionsPerDay") or 0) == 0 and (p.get("emissionsPerDay") or 0) > 0:
            msgs.append(f"Emissions on: {p['symbol']} now earns {p['emissionsToken']} (APR {p['apr']:.1f}%).")
        elif (was.get("emissionsPerDay") or 0) > 0 and (p.get("emissionsPerDay") or 0) == 0:
            msgs.append(f"Emissions off: {p['symbol']} stopped earning {was['emissionsToken']}.")
        elif (was.get("apr") or 0) >= 5 and (p.get("apr") or 0) >= 2 * (was.get("apr") or 0):
            msgs.append(f"APR up: {p['symbol']} went from {was['apr']:.1f}% to {p['apr']:.1f}%.")
    # A burst of "new" pools means the scout started reading pools it couldn't see before (a new
    # factory, say), not that they all launched at once: one message instead of dozens.
    new = [m for m in msgs if m.startswith("New pool: ")]
    if len(new) > 5:
        msgs = [m for m in msgs if not m.startswith("New pool: ")] + [f"Now tracking {len(new)} more pools with real liquidity."]
    # Many changes in one scan (after an upgrade, or a new epoch's votes) go out as one message with
    # the first few, so the channel isn't flooded. POOL_NEWS_MAX sets how many single messages are fine.
    if len(msgs) > MAX_NEWS:
        msgs = [f"{len(msgs)} pool changes this scan, including:\n- " + "\n- ".join(msgs[:MAX_NEWS])]
    return msgs
