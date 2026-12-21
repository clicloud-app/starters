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
    # Sugar only prices tokens it marks listed or emerging, and on Base that leaves out USDC and AERO, so
    # every APR and emission came out as 0. Pricing every token is ~1,000 oracle calls a scan, so add
    # just the ones that matter: USDC, AERO, the native token and the oracle's routing tokens (WETH,
    # cbBTC and the main stables), which together cover emissions and the TVL of the big pools.
    must = {a.lower() for a in self.get_price_connectors()} | {self.settings.stable_token_addr.lower(), self.settings.token_addr.lower()}
    must |= {a.strip().lower() for a in (os.environ.get("PRICE_EXTRA_TOKENS") or "").split(",") if a.strip()}
    request_tokens = list({t.token_address: t for t in tokens
                           if t.is_native or t.listed or t.emerging or t.token_address.lower() in must}.values())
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
            out.update(await _v3_positions(chain.web3, w))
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
        out = snapshot(wallet, await _wallet_positions(chain, wallet))
        out.update(await _v3_positions(chain.web3, wallet))
        return out


# ------------------------------------------------------------------------------------------------
# Slipstream V3 positions, read straight from the position NFT contract.
#
# Aerodrome's newer concentrated-liquidity positions ("Slipstream V3 Deposit", AERO-CL) live in a
# position manager that this Sugar release doesn't know about, so Sugar's positions() never returns
# them. This reads a wallet's V3 positions directly: which pool, the range, whether the price is in it,
# what it holds and its uncollected fees. SLIPSTREAM_NFPMS lists the position managers to look in.

_NFPMS = [a.strip() for a in (os.environ.get("SLIPSTREAM_NFPMS") or "0x4857DB576eE0e45F10525eC59527BfD10beeC60b").split(",") if a.strip()]
_ORACLE = "0x3B06c787711ecb5624cE65AC8F26cde10831eb0C"
_USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
_WETH = "0x4200000000000000000000000000000000000006"

_NFPM_ABI = [
    {"name": "balanceOf", "type": "function", "stateMutability": "view", "inputs": [{"name": "o", "type": "address"}], "outputs": [{"name": "", "type": "uint256"}]},
    {"name": "tokenOfOwnerByIndex", "type": "function", "stateMutability": "view", "inputs": [{"name": "o", "type": "address"}, {"name": "i", "type": "uint256"}], "outputs": [{"name": "", "type": "uint256"}]},
    {"name": "factory", "type": "function", "stateMutability": "view", "inputs": [], "outputs": [{"name": "", "type": "address"}]},
    {"name": "positions", "type": "function", "stateMutability": "view", "inputs": [{"name": "id", "type": "uint256"}], "outputs": [
        {"name": "nonce", "type": "uint96"}, {"name": "operator", "type": "address"}, {"name": "token0", "type": "address"},
        {"name": "token1", "type": "address"}, {"name": "tickSpacing", "type": "int24"}, {"name": "tickLower", "type": "int24"},
        {"name": "tickUpper", "type": "int24"}, {"name": "liquidity", "type": "uint128"}, {"name": "fg0", "type": "uint256"},
        {"name": "fg1", "type": "uint256"}, {"name": "owed0", "type": "uint128"}, {"name": "owed1", "type": "uint128"}]},
]
_FACTORY_ABI = [{"name": "getPool", "type": "function", "stateMutability": "view", "inputs": [{"name": "a", "type": "address"}, {"name": "b", "type": "address"}, {"name": "s", "type": "int24"}], "outputs": [{"name": "", "type": "address"}]}]
_POOL_ABI = [{"name": "slot0", "type": "function", "stateMutability": "view", "inputs": [], "outputs": [
    {"name": "sqrtPriceX96", "type": "uint160"}, {"name": "tick", "type": "int24"}, {"name": "a", "type": "uint16"},
    {"name": "b", "type": "uint16"}, {"name": "c", "type": "uint16"}, {"name": "d", "type": "bool"}]}]
_ERC20_ABI = [
    {"name": "symbol", "type": "function", "stateMutability": "view", "inputs": [], "outputs": [{"name": "", "type": "string"}]},
    {"name": "decimals", "type": "function", "stateMutability": "view", "inputs": [], "outputs": [{"name": "", "type": "uint8"}]},
]
_ORACLE_ABI = [{"name": "getManyRatesToEthWithCustomConnectors", "type": "function", "stateMutability": "view", "inputs": [
    {"name": "srcTokens", "type": "address[]"}, {"name": "useWrappers", "type": "bool"}, {"name": "customConnectors", "type": "address[]"},
    {"name": "thresholdFilter", "type": "uint256"}], "outputs": [{"name": "", "type": "uint256[]"}]}]
_CONNECTORS = [_USDC, "0x940181a94A35A4569E4529A3CDfB74e38FD98631", _WETH, "0x50c5725949A6F0c72E6C4a641F24049A917DB0Cb"]


def amounts(liquidity: int, sqrt_price_x96: int, tick_lower: int, tick_upper: int) -> tuple[float, float]:
    """Raw token amounts held by a concentrated position (Uniswap v3 maths)."""
    p = sqrt_price_x96 / 2**96
    a, b = 1.0001 ** (tick_lower / 2), 1.0001 ** (tick_upper / 2)
    if p <= a:
        return liquidity * (b - a) / (a * b), 0.0
    if p >= b:
        return 0.0, liquidity * (b - a)
    return liquidity * (b - p) / (p * b), liquidity * (p - a)


def usd_prices(rates: dict[str, int], decimals: dict[str, int]) -> dict[str, float]:
    """Oracle rates (to ETH, scaled by the token's decimals) as USD prices, through USDC's rate."""
    norm = {}
    for t, r in rates.items():
        d = decimals[t]
        norm[t] = r // 10 ** (18 - d) if d <= 18 else r * 10 ** (d - 18)
    usdc = norm.get(_USDC)
    return {t: (n / usdc if usdc else 0.0) for t, n in norm.items()}


async def _v3_positions(web3, wallet: str) -> dict:
    gate = asyncio.Semaphore(_CONCURRENCY)
    owner = web3.to_checksum_address(wallet)
    found = []
    for addr in _NFPMS:
        nfpm = web3.eth.contract(address=web3.to_checksum_address(addr), abi=_NFPM_ABI)
        count = await _call(gate, nfpm.functions.balanceOf(owner))
        if not count:
            continue
        factory = web3.eth.contract(address=await _call(gate, nfpm.functions.factory()), abi=_FACTORY_ABI)
        for i in range(count):
            pid = await _call(gate, nfpm.functions.tokenOfOwnerByIndex(owner, i))
            found.append((factory, pid, await _call(gate, nfpm.functions.positions(pid))))
    if not found:
        return {}
    tokens = sorted({p[2] for _, _, p in found} | {p[3] for _, _, p in found} | {_USDC})
    meta = {}
    for t in tokens:
        erc = web3.eth.contract(address=t, abi=_ERC20_ABI)
        meta[t] = (await _call(gate, erc.functions.symbol()), await _call(gate, erc.functions.decimals()))
    oracle = web3.eth.contract(address=_ORACLE, abi=_ORACLE_ABI)
    rates = await _call(gate, oracle.functions.getManyRatesToEthWithCustomConnectors(tokens, False, _CONNECTORS, 10))
    prices = usd_prices(dict(zip(tokens, rates)), {t: meta[t][1] for t in tokens})
    out = {}
    for factory, pid, p in found:
        t0, t1, spacing, lo, hi, liq, owed0, owed1 = p[2], p[3], p[4], p[5], p[6], p[7], p[10], p[11]
        pool_addr = await _call(gate, factory.functions.getPool(t0, t1, spacing))
        pool = web3.eth.contract(address=pool_addr, abi=_POOL_ABI)
        sqrt_price, tick = (await _call(gate, pool.functions.slot0()))[:2]
        a0, a1 = amounts(liq, sqrt_price, lo, hi)
        (s0, d0), (s1, d1) = meta[t0], meta[t1]
        v0, v1 = a0 / 10**d0, a1 / 10**d1
        f0, f1 = owed0 / 10**d0, owed1 / 10**d1
        p0, p1 = prices.get(t0) or 0.0, prices.get(t1) or 0.0
        out[f"{wallet.lower()}:{pool_addr.lower()}:{pid}"] = {
            "wallet": wallet,
            "pool": pool_addr,
            "symbol": f"CL{spacing}-{s0}/{s1}",
            "id": pid,
            "cl": True,
            "in_range": lo <= tick < hi,
            "tick": tick,
            "tick_lower": lo,
            "tick_upper": hi,
            "staked": False,
            "value_usd": v0 * p0 + v1 * p1 if (p0 or p1) else None,
            "fees_usd": f0 * p0 + f1 * p1 if (p0 or p1) else None,
            "emissions": 0.0,
            "emissions_symbol": "",
            "emissions_usd": None,
            "apr": None,
        }
    return out
