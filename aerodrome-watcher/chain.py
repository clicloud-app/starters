"""Reads positions from Aerodrome on Base through Sugar. Read-only: no key, nothing is signed.

Aerodrome has tens of thousands of pools, and Sugar reads them in pages. Out of the box it asks for every
page at once, which on a small instance (and on most RPC plans) ends in timeouts: the replies pile up
faster than they can be decoded. So this file:

- reads pages and prices as plain calls, a few at a time (SUGAR_CONCURRENCY, default 2), each with a
  generous timeout (RPC_TIMEOUT_SECONDS, default 180) and a couple of retries;
- reads the full pool list once and shares it between the pool scan and the position check for
  POOLS_CACHE_MINUTES (default 20), instead of each downloading everything again;
- finds a wallet's positions with Sugar's positions() reader, which returns only that wallet's entries.
"""
from __future__ import annotations

import asyncio
import os
import threading
import time

import sugar.chains as _sugar_chains
from aiohttp import ClientTimeout
from sugar.chains import AsyncBaseChain

from scout import pool_row
from watcher import snapshot

PUBLIC_RPC = "https://mainnet.base.org"

_TIMEOUT = float(os.environ.get("RPC_TIMEOUT_SECONDS") or 180)
_CONCURRENCY = max(1, int(os.environ.get("SUGAR_CONCURRENCY") or 2))
_POOLS_TTL = float(os.environ.get("POOLS_CACHE_MINUTES") or 20) * 60

# Sugar builds its own web3 provider, so wrap the class it uses to give every request the longer timeout.
_Provider = _sugar_chains.AsyncHTTPProvider
if not getattr(_Provider, "_scout_timeout", False):

    def _provider(endpoint_uri=None, request_kwargs=None, **kwargs):
        kw = dict(request_kwargs or {})
        kw.setdefault("timeout", ClientTimeout(total=_TIMEOUT))
        return _Provider(endpoint_uri, request_kwargs=kw, **kwargs)

    _provider._scout_timeout = True  # type: ignore[attr-defined]
    _sugar_chains.AsyncHTTPProvider = _provider


_RETRIES = 3


async def _call(gate, fn):
    """One eth_call, a few at a time across the app, retried a couple of times if the RPC hiccups."""
    for attempt in range(_RETRIES):
        try:
            async with gate:
                return await fn.call()
        except Exception:  # noqa: BLE001 - retried, then raised to the caller with the real error
            if attempt == _RETRIES - 1:
                raise
            await asyncio.sleep(1.5 * (attempt + 1))


async def _apaginate(self, f):
    """Sugar's pager, as plain calls a few at a time.

    Sugar sends its pages as JSON-RPC batches. Some RPC providers answer a batch short or out of order,
    and web3 then pairs replies with the wrong requests, so pages (or prices) silently go missing. Plain
    calls avoid that, and a small number in flight keeps a small instance from timing out.
    """
    pool_count = await self.get_pool_count()
    gate = asyncio.Semaphore(_CONCURRENCY)
    pages = [page for batch in self.get_pool_paginator(pool_count) for page in batch]
    results = await asyncio.gather(*[_call(gate, f(limit, offset)) for offset, limit in pages])
    return [row for rows in results for row in rows]


async def _get_prices(self, tokens, max_retries: int = 3):
    """Sugar's price read, as plain calls a few at a time (see _apaginate for why)."""
    # Sugar only prices tokens it marks listed or emerging, and on Base that leaves out nearly everything
    # (USDC and AERO included), so every APR and emission came out as 0. Price every token instead: the
    # oracle returns 0 for the ones it can't route, which is the same as not asking.
    request_tokens = list({t.token_address: t for t in tokens}.values())
    size = self.settings.price_batch_size
    chunks = [request_tokens[i : i + size] for i in range(0, len(request_tokens), size)]
    connectors = self.get_price_connectors()
    gate = asyncio.Semaphore(_CONCURRENCY)
    results = await asyncio.gather(*[
        _call(gate, self.prices.functions.getManyRatesToEthWithCustomConnectors(
            [t.wrapped_token_address or t.token_address for t in c], False, connectors, self.settings.price_threshold_filter))
        for c in chunks
    ])
    rates = {t.token_address: r for c, rs in zip(chunks, results) for t, r in zip(c, rs)}
    stable = self.settings.stable_token_addr
    if stable in {t.token_address for t in tokens} and not rates.get(stable):
        # Ask for USDC on its own: in a big request the oracle sometimes leaves it at 0.
        asked = any(t.token_address == stable for t in request_tokens)
        alone = await _call(gate, self.prices.functions.getManyRatesToEthWithCustomConnectors([stable], False, connectors, self.settings.price_threshold_filter))
        print(f"USDC rate was {rates.get(stable)!r} in the batch (asked for it: {asked}); on its own: {alone!r}", flush=True)
        if alone and alone[0]:
            rates[stable] = alone[0]
        else:
            raise RuntimeError("the price oracle returned no USDC rate, so no prices can be worked out this time")
    return [rates.get(t.token_address, 0) for t in tokens]


if not getattr(AsyncBaseChain.apaginate, "_scout_paged", False):
    _apaginate._scout_paged = True  # type: ignore[attr-defined]
    AsyncBaseChain.apaginate = _apaginate
    AsyncBaseChain._get_prices = _get_prices


def _rpc() -> str:
    # Sugar reads SUGAR_RPC_URI_8453 itself, but an empty value (no RPC given) would leave it with no
    # URL at all, so always pass one: yours, or Base's public endpoint.
    return (os.environ.get("SUGAR_RPC_URI_8453") or "").strip() or PUBLIC_RPC


# The full pool list (Sugar LiquidityPool objects), shared by the scan and the position check.
_pools_lock = threading.Lock()
_pools: list = []
_pools_at = 0.0


async def _all_pools(chain) -> list:
    global _pools, _pools_at
    if _pools and time.time() - _pools_at < _POOLS_TTL:
        return _pools
    pools = await chain.get_pools()
    _pools, _pools_at = pools, time.time()
    return pools


def _locked(fn):
    """One full pool read at a time across the app's threads: the second caller then gets the cache."""

    async def run(*args):
        # The lock is held while this thread's event loop runs the read; other threads wait their turn.
        await asyncio.to_thread(_pools_lock.acquire)
        try:
            return await fn(*args)
        finally:
            _pools_lock.release()

    return run


@_locked
async def _wallet_positions(chain, wallet: str) -> list:
    pools = await _all_pools(chain)
    raw = await chain.apaginate(lambda limit, offset: chain.sugar.functions.positions(limit, offset, wallet))
    return chain.prepare_positions(raw, pools)


async def read(wallets: list[str]) -> dict:
    """One snapshot covering every watched wallet."""
    out: dict = {}
    async with AsyncBaseChain(rpc_uri=_rpc()) as chain:
        for w in wallets:
            out.update(snapshot(w, await _wallet_positions(chain, w)))
    return out


@_locked
async def _fresh_pools(chain) -> list:
    global _pools_at
    _pools_at = 0.0  # the scan always reads fresh, and leaves the result for the position check
    return await _all_pools(chain)


async def read_pools() -> dict:
    """Every Aerodrome pool on Base, as plain rows keyed by address (lower case)."""
    async with AsyncBaseChain(rpc_uri=_rpc()) as chain:
        pools = await _fresh_pools(chain)
    return {p.lp.lower(): pool_row(p) for p in pools}


async def read_wallet(wallet: str) -> dict:
    """One wallet's positions, for the paid tool that looks up any wallet."""
    async with AsyncBaseChain(rpc_uri=_rpc()) as chain:
        return snapshot(wallet, await _wallet_positions(chain, wallet))
