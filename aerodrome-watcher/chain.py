"""Reads positions from Aerodrome on Base through Sugar. Read-only: no key, nothing is signed."""
from __future__ import annotations

import os

import sugar.chains as _sugar_chains
from aiohttp import ClientTimeout
from sugar.chains import AsyncBaseChain

from scout import pool_row
from watcher import snapshot

PUBLIC_RPC = "https://mainnet.base.org"

# Sugar reads every Aerodrome pool in a few large batched calls, and on most RPC providers one batch takes
# longer than web3's 30-second default, so the scan and the position check time out. Give each request
# RPC_TIMEOUT_SECONDS (default 180) instead. Sugar builds its own provider, so this wraps the class it uses.
_TIMEOUT = float(os.environ.get("RPC_TIMEOUT_SECONDS") or 180)
_Provider = _sugar_chains.AsyncHTTPProvider
if not getattr(_Provider, "_scout_timeout", False):

    def _provider(endpoint_uri=None, request_kwargs=None, **kwargs):
        kw = dict(request_kwargs or {})
        kw.setdefault("timeout", ClientTimeout(total=_TIMEOUT))
        return _Provider(endpoint_uri, request_kwargs=kw, **kwargs)

    _provider._scout_timeout = True  # type: ignore[attr-defined]
    _sugar_chains.AsyncHTTPProvider = _provider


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


async def read_pools() -> dict:
    """Every Aerodrome pool on Base, as plain rows keyed by address (lower case)."""
    rpc = (os.environ.get("SUGAR_RPC_URI_8453") or "").strip() or PUBLIC_RPC
    async with AsyncBaseChain(rpc_uri=rpc) as chain:
        pools = await chain.get_pools()
    return {p.lp.lower(): pool_row(p) for p in pools}


async def read_wallet(wallet: str) -> dict:
    """One wallet's positions, for the paid tool that looks up any wallet."""
    rpc = (os.environ.get("SUGAR_RPC_URI_8453") or "").strip() or PUBLIC_RPC
    async with AsyncBaseChain(rpc_uri=rpc) as chain:
        return snapshot(wallet, await chain.get_positions(wallet))
