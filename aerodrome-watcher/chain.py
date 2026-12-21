"""Reads positions from Aerodrome on Base through Sugar. Read-only: no key, nothing is signed.

Aerodrome has tens of thousands of pools, and Sugar reads them in pages. Out of the box it asks for every
page at once, which on a small instance (and on most RPC plans) ends in timeouts: the replies pile up
faster than they can be decoded. So this file:

- reads a few pages at a time (SUGAR_CONCURRENCY, default 2), each request with a generous timeout
  (RPC_TIMEOUT_SECONDS, default 180);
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
_BATCH = max(1, int(os.environ.get("SUGAR_BATCH") or 2))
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


async def _apaginate(self, f):
    """Sugar's pager, a few pages in flight instead of all of them."""
    pool_count = await self.get_pool_count()
    gate = asyncio.Semaphore(_CONCURRENCY)

    async def one(batch):
        async with gate:
            async with self.web3.batch_requests() as batcher:
                for offset, limit in batch:
                    batcher.add(f(limit, offset))
                return [row for rows in await batcher.async_execute() for row in rows]

    pages = await asyncio.gather(*[one(b) for b in self.get_pool_paginator(pool_count, batch_size=_BATCH)])
    return [row for page in pages for row in page]


_PRICE_GROUP = max(1, int(os.environ.get("SUGAR_PRICE_GROUP") or 8))


async def _get_prices(self, tokens, max_retries: int = 3):
    """Sugar's price read, sent as several small requests instead of one with every token in it."""
    request_tokens = self.get_price_request_tokens(list(tokens))
    chunks = [request_tokens[i : i + self.settings.price_batch_size] for i in range(0, len(request_tokens), self.settings.price_batch_size)]
    connectors = self.get_price_connectors()

    async def ask(cs):
        out = []
        for g in range(0, len(cs), _PRICE_GROUP):
            async with self.web3.batch_requests() as b:
                for c in cs[g : g + _PRICE_GROUP]:
                    b.add(self.prices.functions.getManyRatesToEthWithCustomConnectors(
                        [t.wrapped_token_address or t.token_address for t in c], False, connectors, self.settings.price_threshold_filter))
                out.extend(await b.async_execute())
        return out

    results = await ask(chunks) if chunks else []
    for _ in range(max_retries):
        failed = [i for i, r in enumerate(results) if not isinstance(r, list)]
        if not failed:
            break
        retry = await ask([chunks[i] for i in failed])
        for j, i in enumerate(failed):
            results[i] = retry[j]
    bad = [r for r in results if not isinstance(r, list)]
    if bad:
        raise RuntimeError(f"price oracle: {len(bad)}/{len(results)} requests failed ({type(bad[0]).__name__}: {bad[0]})")
    rates = {t.token_address: r for c, rs in zip(chunks, results) for t, r in zip(c, rs)}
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
