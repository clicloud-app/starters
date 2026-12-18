"""Reads positions from Aerodrome on Base through Sugar. Read-only: no key, nothing is signed."""
from __future__ import annotations

import os

from sugar.chains import AsyncBaseChain

from watcher import snapshot

PUBLIC_RPC = "https://mainnet.base.org"


async def read(wallets: list[str]) -> dict:
    """One snapshot covering every watched wallet."""
    # Sugar reads SUGAR_RPC_URI_8453 itself, but an empty value (no RPC given) would leave it with no
    # URL at all, so always pass one: yours, or Base's public endpoint.
    rpc = (os.environ.get("SUGAR_RPC_URI_8453") or "").strip() or PUBLIC_RPC
    out: dict = {}
    async with AsyncBaseChain(rpc_uri=rpc) as chain:
        for w in wallets:
            out.update(snapshot(w, await chain.get_positions(w)))
    return out
