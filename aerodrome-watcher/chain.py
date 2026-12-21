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
import re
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
    """Every Aerodrome pool on Base, as plain rows keyed by address (lower case): the V3 pools read
    directly, plus the older pools through Sugar (SUGAR_POOLS=off skips those)."""
    async with AsyncBaseChain(rpc_uri=_rpc()) as chain:
        rows = await read_v3_pools(chain.web3)
        if (os.environ.get("SUGAR_POOLS") or "on").strip().lower() not in ("off", "0", "false", "no"):
            try:
                pools = await _fresh_pools(chain)
                rows = {**{p.lp.lower(): pool_row(p) for p in pools}, **rows}
            except Exception as e:  # noqa: BLE001 - the V3 pools are still worth showing
                print(f"Couldn't read the older pools through Sugar: {type(e).__name__}: {e}", flush=True)
    return rows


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
    {"name": "b", "type": "uint16"}, {"name": "c", "type": "uint16"}, {"name": "d", "type": "bool"}]},
    {"name": "getFeeGrowthInside", "type": "function", "stateMutability": "view", "inputs": [
        {"name": "tickLower", "type": "int24"}, {"name": "tickUpper", "type": "int24"}], "outputs": [
        {"name": "feeGrowthInside0X128", "type": "uint256"}, {"name": "feeGrowthInside1X128", "type": "uint256"}]}]


def uncollected(owed: int, growth_inside_now: int, growth_inside_last: int, liquidity: int) -> int:
    """A position's fees not yet collected, in raw token units (Uniswap v3 maths).

    tokensOwed only holds what was settled the last time the position was touched; everything earned
    since sits in the pool's fee growth inside the range, past the position's last snapshot of it."""
    return owed + ((growth_inside_now - growth_inside_last) % 2**256) * liquidity // 2**128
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


_GAUGE_ABI = [
    {"name": "stakedValues", "type": "function", "stateMutability": "view", "inputs": [{"name": "depositor", "type": "address"}], "outputs": [{"name": "", "type": "uint256[]"}]},
    {"name": "earned", "type": "function", "stateMutability": "view", "inputs": [{"name": "account", "type": "address"}, {"name": "tokenIds", "type": "uint256[]"}], "outputs": [{"name": "", "type": "uint256"}]},
    {"name": "nft", "type": "function", "stateMutability": "view", "inputs": [], "outputs": [{"name": "", "type": "address"}]},
]
_STAKED_LENGTH = ("0xae775c32", ["uint256"])  # gauge.stakedLength(address)


def range_view(tick: int, lo: int, hi: int, d0: int, d1: int) -> dict:
    """The price (token1 per token0) against a position's range, and how close it is to an edge."""
    price = lambda t: 1.0001**t * 10 ** (d0 - d1)  # noqa: E731
    out = {"price": price(tick), "price_lower": price(lo), "price_upper": price(hi), "edge_pct": None, "edge_side": None}
    if lo <= tick < hi:
        up, down = (1.0001 ** (hi - tick) - 1) * 100, (1 - 1.0001 ** (lo - tick)) * 100
        out["edge_pct"], out["edge_side"] = (up, "top") if up <= down else (down, "bottom")
    return out


async def _v3_positions(web3, wallet: str) -> dict:
    """A wallet's Slipstream V3 positions: in the wallet, and staked in a gauge for AERO."""
    gate = asyncio.Semaphore(_CONCURRENCY)
    owner = web3.to_checksum_address(wallet)
    found = []  # (nfpm, pid, position tuple, gauge or None)
    for addr in _NFPMS:
        nfpm = web3.eth.contract(address=web3.to_checksum_address(addr), abi=_NFPM_ABI)
        count = await _call(gate, nfpm.functions.balanceOf(owner))
        for i in range(count or 0):
            pid = await _call(gate, nfpm.functions.tokenOfOwnerByIndex(owner, i))
            found.append((nfpm, pid, await _call(gate, nfpm.functions.positions(pid)), None))
    # Staked positions belong to their gauge, not the wallet: ask every V3 gauge how many it holds for
    # this wallet (one multicall), then read just those.
    static, _ = await _v3_static(web3, gate)
    gauges = sorted({m["gauge"] for m in static.values() if m.get("gauge") and int(m["gauge"], 16)})
    counts = await _multicall(web3, gate, [(g, _STAKED_LENGTH[0] + format(int(owner, 16), "064x"), _STAKED_LENGTH[1]) for g in gauges]) if gauges else []
    for g, n in zip(gauges, counts):
        if not n:
            continue
        gauge = web3.eth.contract(address=g, abi=_GAUGE_ABI)
        nfpm = web3.eth.contract(address=await _call(gate, gauge.functions.nft()), abi=_NFPM_ABI)
        for pid in await _call(gate, gauge.functions.stakedValues(owner)):
            found.append((nfpm, pid, await _call(gate, nfpm.functions.positions(pid)), gauge))
    if not found:
        return {}
    tokens = sorted({p[2] for _, _, p, _ in found} | {p[3] for _, _, p, _ in found} | {_USDC, web3.to_checksum_address(_AERO)})
    meta = {}
    for t in tokens:
        erc = web3.eth.contract(address=t, abi=_ERC20_ABI)
        meta[t] = (await _call(gate, erc.functions.symbol()), await _call(gate, erc.functions.decimals()))
    oracle = web3.eth.contract(address=_ORACLE, abi=_ORACLE_ABI)
    rates = await _call(gate, oracle.functions.getManyRatesToEthWithCustomConnectors(tokens, False, _CONNECTORS, 10))
    prices = usd_prices(dict(zip(tokens, rates)), {t: meta[t][1] for t in tokens})
    aero_price = _aero_price() or prices.get(web3.to_checksum_address(_AERO)) or 0.0
    out = {}
    for nfpm, pid, p, gauge in found:
        t0, t1, spacing, lo, hi, liq, owed0, owed1 = p[2], p[3], p[4], p[5], p[6], p[7], p[10], p[11]
        factory = web3.eth.contract(address=await _call(gate, nfpm.functions.factory()), abi=_FACTORY_ABI)
        pool_addr = await _call(gate, factory.functions.getPool(t0, t1, spacing))
        pool = web3.eth.contract(address=pool_addr, abi=_POOL_ABI)
        sqrt_price, tick = (await _call(gate, pool.functions.slot0()))[:2]
        a0, a1 = amounts(liq, sqrt_price, lo, hi)
        (s0, d0), (s1, d1) = meta[t0], meta[t1]
        p0, p1 = prices.get(t0) or 0.0, prices.get(t1) or 0.0
        priced = bool(p0 or p1)
        if gauge is None:
            # Unstaked: earns trading fees. Settled ones are in tokensOwed; the rest is still in the pool.
            inside0, inside1 = await _call(gate, pool.functions.getFeeGrowthInside(lo, hi))
            f0 = uncollected(owed0, inside0, p[8], liq) / 10**d0
            f1 = uncollected(owed1, inside1, p[9], liq) / 10**d1
            fees_usd, em = (f0 * p0 + f1 * p1 if priced else None), 0.0
        else:
            # Staked: earns AERO instead (its trading fees go to voters).
            fees_usd = None
            em = (await _call(gate, gauge.functions.earned(owner, [pid]))) / 1e18
        row = _pool_rows.get(pool_addr.lower(), {})
        out[f"{wallet.lower()}:{pool_addr.lower()}:{pid}"] = {
            "wallet": wallet,
            "pool": pool_addr,
            "symbol": f"CL{spacing}-{s0}/{s1}",
            "token0": s0,
            "token1": s1,
            "id": pid,
            "cl": True,
            "in_range": lo <= tick < hi,
            "tick": tick,
            "tick_lower": lo,
            "tick_upper": hi,
            **range_view(tick, lo, hi, d0, d1),
            "staked": gauge is not None,
            "value_usd": a0 / 10**d0 * p0 + a1 / 10**d1 * p1 if priced else None,
            "fees_usd": fees_usd,
            "emissions": em,
            "emissions_symbol": "AERO" if gauge is not None else "",
            "emissions_usd": em * aero_price if gauge is not None and aero_price else None,
            "apr": (row.get("emissionsApr") if gauge is not None else row.get("feeApr")) if row else None,
            "url": pool_url(t0, t1, spacing),
        }
    return out


# ------------------------------------------------------------------------------------------------
# Slipstream V3 pools.
#
# Sugar's contracts only know the older Aerodrome factories, so the pool scan above never sees V3
# pools, where most liquidity and every live emission now are. This reads them straight from the V3
# factory. V3 gauges have no reward rate to read: emissions accrue in each pool's rewardGrowthGlobalX128
# (and fees in feeGrowthGlobal0/1X128). So the scan reads those now and GROWTH_WINDOW_BLOCKS ago
# (default 1,800, about an hour on Base): the change times the pool's liquidity is what it paid out.
# Fees only accrue on swaps, so their change is exact for the window. Emissions use the reward counter
# against the pool's seconds-per-staked-liquidity counter (see emission_rate), which is exact too.

_V3_FACTORIES = [a.strip() for a in (os.environ.get("SLIPSTREAM_FACTORIES") or "0x9cb220581b91b0c83223012fe69688b92ad07a76").split(",") if a.strip()]
_AERO = "0x940181a94A35A4569E4529A3CDfB74e38FD98631"  # legacy AERO: what the oracle prices
# Aero's AERO since the Oct 2026 merger (1:1 with legacy). Gauges pay this; it's priced first when it can be.
_AERO_NEW = "0x3f5bF3EdAc59d650D8fDf9657a71F2f904A3a4Ee"
_MULTICALL = "0xcA11bde05977b3631167028862bE2a173976CA11"
_WINDOW = int(os.environ.get("GROWTH_WINDOW_BLOCKS") or 1800)
_LONG_WINDOW = int(os.environ.get("GROWTH_LONG_WINDOW_BLOCKS") or 43_200)  # a day: for quiet pools
_CHUNK = int(os.environ.get("MULTICALL_CHUNK") or 250)
Q128 = 2**128
YEAR = 365 * 24 * 60 * 60

_MULTICALL_ABI = [{"name": "aggregate3", "type": "function", "stateMutability": "view", "inputs": [{"name": "calls", "type": "tuple[]", "components": [
    {"name": "target", "type": "address"}, {"name": "allowFailure", "type": "bool"}, {"name": "callData", "type": "bytes"}]}],
    "outputs": [{"name": "", "type": "tuple[]", "components": [{"name": "success", "type": "bool"}, {"name": "returnData", "type": "bytes"}]}]}]

# (name, selector, output types) for the reads below; selectors are the 4-byte function ids.
_V3_FACTORY_CALLS = {"allPoolsLength": ("0xefde4e64", ["uint256"]), "allPools": ("0x41d1de97", ["address"])}
_V3_POOL_CALLS = {
    "token0": ("0x0dfe1681", ["address"]),
    "token1": ("0xd21220a7", ["address"]),
    "tickSpacing": ("0xd0c93a7c", ["int24"]),
    "fee": ("0xddca3f43", ["uint24"]),
    "liquidity": ("0x1a686502", ["uint128"]),
    "stakedLiquidity": ("0x3ab04b20", ["uint128"]),
    "gauge": ("0xa6f19c84", ["address"]),
    "rewardGrowth": ("0x57806ada", ["uint256"]),
    "feeGrowth0": ("0xf3058399", ["uint256"]),
    "feeGrowth1": ("0x46141319", ["uint256"]),
    "lastUpdated": ("0xd0b06f5d", ["uint48"]),
    "secondsPerStaked": ("0x00d0139a", ["uint160"]),
}
_GROWTH = ("rewardGrowth", "feeGrowth0", "feeGrowth1", "lastUpdated", "secondsPerStaked")
_BALANCE = "0x70a08231"
_SYMBOL, _DECIMALS = ("0x95d89b41", ["string"]), ("0x313ce567", ["uint8"])


async def _multicall(web3, gate, calls: list[tuple[str, str, list[str]]], block="latest") -> list:
    """Many view calls in a few eth_calls through Multicall3. Each call is (target, calldata, output
    types); each result is the decoded value, or None if that call failed."""
    mc = web3.eth.contract(address=_MULTICALL, abi=_MULTICALL_ABI)
    out: list = []
    for i in range(0, len(calls), _CHUNK):
        part = calls[i : i + _CHUNK]
        fn = mc.functions.aggregate3([(web3.to_checksum_address(t), True, bytes.fromhex(d[2:])) for t, d, _ in part])
        for attempt in range(_RETRIES):
            try:
                async with gate:
                    res = await fn.call(block_identifier=block)
                break
            except Exception:  # noqa: BLE001 - retried, then raised
                if attempt == _RETRIES - 1:
                    raise
                await asyncio.sleep(1.5 * (attempt + 1))
        for (_, _, types), (ok, data) in zip(part, res):
            if not ok or not data:
                out.append(None)
                continue
            try:
                v = [web3.to_checksum_address(x) if t == "address" else x for t, x in zip(types, web3.codec.decode(types, data))]
                out.append(v[0] if len(v) == 1 else tuple(v))
            except Exception:  # noqa: BLE001 - an odd token (bytes32 symbol, say) shows as unknown
                out.append(None)
    return out


def growth_per_second(now: int | None, then: int | None, liquidity: int, seconds: float) -> float:
    """What a pool paid out per second from a growth counter (X128 per unit of liquidity)."""
    if now is None or then is None or not liquidity or seconds <= 0:
        return 0.0
    delta = (now - then) % 2**256  # the counters wrap, like Uniswap v3's
    if delta > 2**255:  # a negative step means a reset, not a payout
        return 0.0
    return delta / Q128 * liquidity / seconds


def emission_rate(growth_now, growth_then, sps_now, sps_then) -> float:
    """Rewards per second over a window, exactly, however staked liquidity moved during it.

    The pool keeps two running sums, both per unit of staked liquidity and updated together:
    rewardGrowthGlobalX128 (rewards) and secondsPerStakedLiquidityCumulativeX128 (seconds). Rewards
    stream at one rate, so the change in the first over the change in the second is that rate. (Using
    one staked-liquidity reading instead swings wildly whenever the price crosses someone's range.)"""
    if None in (growth_now, growth_then, sps_now, sps_then):
        return 0.0
    dg = (growth_now - growth_then) % 2**256
    ds = (sps_now - sps_then) % 2**160
    if dg > 2**255 or ds == 0 or ds > 2**159:
        return 0.0
    return dg / ds


# Pool pairs, tick spacings, gauges and token names never change, so they're read once and kept for
# STATIC_CACHE_HOURS (default 6); each scan then only reads what moves. New pools join at the next
# refresh, or sooner: a scan that sees the factory's pool count grow reads just the new ones.
_STATIC_TTL = float(os.environ.get("STATIC_CACHE_HOURS") or 6) * 3600
_STATIC_CALLS = ("token0", "token1", "tickSpacing", "gauge")
_DYNAMIC_CALLS = ("fee", "liquidity", "stakedLiquidity", "rewardGrowth", "feeGrowth0", "feeGrowth1", "lastUpdated", "secondsPerStaked")
_static: dict = {"at": 0.0, "pools": {}, "tokens": {}}
_static_lock = threading.Lock()
# The last scan's rows, so a position can show its pool's APR without another scan.
_pool_rows: dict = {}
HOT_APR = float(os.environ.get("HOT_APR") or 1000)
STOCK = re.compile(r"^[A-Z0-9]{1,6}c$")  # tokenized stocks on Base: ORCLc, HOODc, AMDc…


async def _v3_static(web3, gate, now: float | None = None) -> tuple[dict, dict]:
    """{pool: {token0, token1, tickSpacing, gauge}} and {token: (symbol, decimals)}, cached."""
    now = time.time() if now is None else now
    with _static_lock:
        cached = dict(_static["pools"]), dict(_static["tokens"]), _static["at"]
    pools_meta, tokens_meta, at = cached
    addrs: list[str] = []
    for f in _V3_FACTORIES:
        sel, types = _V3_FACTORY_CALLS["allPoolsLength"]
        (n,) = await _multicall(web3, gate, [(f, sel, types)])
        sel, types = _V3_FACTORY_CALLS["allPools"]
        known = [p for p in pools_meta if pools_meta[p].get("factory") == f.lower()]
        if now - at < _STATIC_TTL and len(known) >= (n or 0):
            addrs += known
            continue
        start = 0 if now - at >= _STATIC_TTL else len(known)
        got = await _multicall(web3, gate, [(f, sel + format(i, "064x"), types) for i in range(start, n or 0)])
        fresh = [p for p in got if p]
        reads = await _multicall(web3, gate, [(p, _V3_POOL_CALLS[k][0], _V3_POOL_CALLS[k][1]) for p in fresh for k in _STATIC_CALLS])
        if start == 0:
            pools_meta = {k: v for k, v in pools_meta.items() if v.get("factory") != f.lower()}
        for i, p in enumerate(fresh):
            m = dict(zip(_STATIC_CALLS, reads[i * len(_STATIC_CALLS) : (i + 1) * len(_STATIC_CALLS)]))
            if m["token0"] and m["token1"]:
                pools_meta[p] = {**m, "factory": f.lower()}
        addrs += [p for p in pools_meta if pools_meta[p]["factory"] == f.lower()]
    need = sorted(({m["token0"] for m in pools_meta.values()} | {m["token1"] for m in pools_meta.values()} | {web3.to_checksum_address(_AERO), web3.to_checksum_address(_USDC)}) - set(tokens_meta))
    if need:
        raw = await _multicall(web3, gate, [c for t in need for c in ((t, _SYMBOL[0], _SYMBOL[1]), (t, _DECIMALS[0], _DECIMALS[1]))])
        for i, t in enumerate(need):
            tokens_meta[t] = (raw[2 * i] or "?", raw[2 * i + 1] if raw[2 * i + 1] is not None else 18)
    with _static_lock:
        refreshed = now - at >= _STATIC_TTL
        _static.update(pools=pools_meta, tokens=tokens_meta, at=now if refreshed else at or now)
    return {p: pools_meta[p] for p in addrs if p in pools_meta}, tokens_meta


def pool_url(token0: str, token1: str, spacing: int) -> str:
    """The pool's deposit page on Aerodrome."""
    return f"https://aerodrome.finance/deposit?token0={token0}&token1={token1}&type={spacing}"


async def read_v3_pools(web3, prices_for=None) -> dict:
    """Every Slipstream V3 pool, as plain rows keyed by address (lower case), like scout.pool_row."""
    gate = asyncio.Semaphore(_CONCURRENCY)
    head = await web3.eth.block_number
    past = max(0, head - _WINDOW)
    t_now = (await web3.eth.get_block(head))["timestamp"]
    t_past = (await web3.eth.get_block(past))["timestamp"]
    seconds = max(1, t_now - t_past)

    static, meta = await _v3_static(web3, gate)
    pools = list(static)
    names = list(_DYNAMIC_CALLS)
    now = await _multicall(web3, gate, [(p, _V3_POOL_CALLS[k][0], _V3_POOL_CALLS[k][1]) for p in pools for k in names])
    then = await _multicall(web3, gate, [(p, _V3_POOL_CALLS[k][0], _V3_POOL_CALLS[k][1]) for p in pools for k in _GROWTH], block=past)
    # Pools whose reward counter didn't move in the short window: look a day back instead, so a quiet
    # pool doesn't read as "emissions off" every time nobody happened to trade it in the last hour.
    quiet = [i for i, p in enumerate(pools) if now[i * len(names) + names.index("lastUpdated")] == then[i * len(_GROWTH) + _GROWTH.index("lastUpdated")]]
    long_past = max(0, head - _LONG_WINDOW)
    longer = await _multicall(web3, gate, [(pools[i], _V3_POOL_CALLS[k][0], _V3_POOL_CALLS[k][1]) for i in quiet for k in ("rewardGrowth", "lastUpdated", "secondsPerStaked")], block=long_past) if quiet else []
    long_by_pool = {pools[i]: tuple(longer[3 * j : 3 * j + 3]) for j, i in enumerate(quiet)}
    info = {}
    for i, p in enumerate(pools):
        row = {**static[p], **dict(zip(names, now[i * len(names) : (i + 1) * len(names)]))}
        row.update({f"{k}_then": v for k, v in zip(_GROWTH, then[i * len(_GROWTH) : (i + 1) * len(_GROWTH)])})
        if p in long_by_pool:
            row["rewardGrowth_then"], row["lastUpdated_then"], row["secondsPerStaked_then"] = long_by_pool[p]
        info[p] = row

    tokens = sorted({r["token0"] for r in info.values()} | {r["token1"] for r in info.values()} | {web3.to_checksum_address(_AERO), web3.to_checksum_address(_USDC)})
    balances = await _multicall(web3, gate, [c for p, r in info.items() for c in (
        (r["token0"], _BALANCE + format(int(p, 16), "064x"), ["uint256"]), (r["token1"], _BALANCE + format(int(p, 16), "064x"), ["uint256"]))])

    prices = await (prices_for or _oracle_prices)(web3, gate, tokens, meta)
    rows = {}
    aero_price = (0.0 if prices_for else _aero_price()) or prices.get(web3.to_checksum_address(_AERO)) or 0.0
    for i, (p, r) in enumerate(info.items()):
        t0, t1 = r["token0"], r["token1"]
        (s0, d0), (s1, d1) = meta[t0], meta[t1]
        b0, b1 = balances[2 * i] or 0, balances[2 * i + 1] or 0
        p0, p1 = prices.get(t0) or 0.0, prices.get(t1) or 0.0
        tvl = b0 / 10**d0 * p0 + b1 / 10**d1 * p1
        liq, staked = r["liquidity"] or 0, r["stakedLiquidity"] or 0
        em_per_s = emission_rate(r["rewardGrowth"], r["rewardGrowth_then"], r["secondsPerStaked"], r["secondsPerStaked_then"]) / 1e18  # AERO
        f0 = growth_per_second(r["feeGrowth0"], r["feeGrowth0_then"], max(liq - staked, 0), seconds) / 10**d0
        f1 = growth_per_second(r["feeGrowth1"], r["feeGrowth1_then"], max(liq - staked, 0), seconds) / 10**d1
        emissions_day = em_per_s * 86400 * aero_price
        fees_day = (f0 * p0 + f1 * p1) * 86400
        # Staked (AERO-earning) liquidity pays the same fee per unit; under Aero those fees go to the sAERO
        # operators allocating to the pool, so this is what allocating there earns (an estimate).
        sf0 = growth_per_second(r["feeGrowth0"], r["feeGrowth0_then"], staked, seconds) / 10**d0
        sf1 = growth_per_second(r["feeGrowth1"], r["feeGrowth1_then"], staked, seconds) / 10**d1
        operator_fees_day = (sf0 * p0 + sf1 * p1) * 86400
        staked_tvl = tvl * staked / liq if liq else 0.0
        unstaked_tvl = max(tvl - staked_tvl, 0.0)
        # Two APRs, because they go to different people: staked liquidity earns AERO (its trading fees
        # go to voters), unstaked liquidity earns the trading fees.
        emissions_apr = emissions_day * 365 / staked_tvl * 100 if staked_tvl > 0 and emissions_day > 0 else 0.0
        fee_apr = fees_day * 365 / unstaked_tvl * 100 if unstaked_tvl > 0 else 0.0
        apr = max(emissions_apr, fee_apr)
        fee = (r["fee"] or 0) / 10_000  # pips to percent
        stocks = [x for x in (s0, s1) if STOCK.match(x)]
        rows[p.lower()] = {
            "address": p,
            "symbol": f"CL{r['tickSpacing']}-{s0}/{s1}",
            "cl": True,
            "fee": fee,
            "tvl": tvl,
            "apr": apr,
            "emissionsApr": emissions_apr,
            "feeApr": fee_apr,
            "hot": apr >= HOT_APR,
            "stocks": stocks,
            "url": pool_url(t0, t1, r["tickSpacing"]),
            "gauge": r["gauge"],
            "volume": fees_day / (fee / 100) if fee else 0.0,
            "emissionsPerDay": emissions_day,
            "operatorFeesPerDay": operator_fees_day,
            "emissionsToken": "AERO" if emissions_day else "",
        }
    _pool_rows.clear()
    _pool_rows.update(rows)
    return rows


_aero_cache = {"price": 0.0, "at": 0.0}


def _aero_price() -> float:
    """Aero's AERO in USD from DefiLlama (cached 5 minutes); 0 when it can't be had."""
    if time.time() - _aero_cache["at"] < 300:
        return _aero_cache["price"]
    try:
        import requests

        coins = requests.get(f"https://coins.llama.fi/prices/current/base:{_AERO_NEW}", timeout=10).json().get("coins", {})
        _aero_cache["price"] = float(next(iter(coins.values()))["price"]) if coins else 0.0
    except Exception:  # noqa: BLE001 - fall back to the legacy token's oracle price
        _aero_cache["price"] = 0.0
    _aero_cache["at"] = time.time()
    return _aero_cache["price"]


async def _oracle_prices(web3, gate, tokens: list[str], meta: dict) -> dict[str, float]:
    """USD prices from Aerodrome's oracle, 40 tokens a call (same oracle and connectors as Sugar)."""
    oracle = web3.eth.contract(address=_ORACLE, abi=_ORACLE_ABI)
    rates: dict[str, int] = {}
    chunks = [tokens[i : i + 40] for i in range(0, len(tokens), 40)]
    got = await asyncio.gather(*[_call(gate, oracle.functions.getManyRatesToEthWithCustomConnectors(c, False, _CONNECTORS, 10)) for c in chunks])
    for c, rs in zip(chunks, got):
        rates.update(zip(c, rs))
    return usd_prices(rates, {t: meta[t][1] for t in tokens})
