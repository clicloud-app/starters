"""Reads Base: JSON-RPC with a fallback, Multicall3 batches, logs in chunks, ERC-20 details and USD prices.

Shared by the Base agent starters (copied into each one by _kit/sync.py; edit it in _kit/, not in a copy).

  RPC_URL   your Base RPC (recommended). Public ones are used after it, and on their own if it's unset.
  NETWORK   base (default) or base-sepolia: picks the public RPCs and the chain id
"""
from __future__ import annotations

import os
import re
import threading
import time

import requests
from eth_abi import decode, encode
from eth_utils import keccak, to_checksum_address

NETWORKS = {
    "base": {"chainId": 8453, "rpcs": ["https://base-rpc.publicnode.com", "https://mainnet.base.org"], "explorer": "https://basescan.org"},
    "base-sepolia": {"chainId": 84532, "rpcs": ["https://base-sepolia-rpc.publicnode.com", "https://sepolia.base.org"], "explorer": "https://sepolia.basescan.org"},
}


def network() -> str:
    n = (os.environ.get("NETWORK") or "base").strip().lower()
    return n if n in NETWORKS else "base"


def chain_id() -> int:
    return NETWORKS[network()]["chainId"]


def explorer() -> str:
    return NETWORKS[network()]["explorer"]
MULTICALL3 = "0xcA11bde05977b3631167028862bE2a173976CA11"
ZERO = "0x0000000000000000000000000000000000000000"
ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
# Tokens most Base agents care about (symbol, decimals) so pages work before any lookup.
KNOWN = {
    "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913": ("USDC", 6),
    "0x4200000000000000000000000000000000000006": ("WETH", 18),
    "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf": ("cbBTC", 8),
    "0x3f5bf3edac59d650d8fdf9657a71f2f904a3a4ee": ("AERO", 18),  # Aero's AERO (since the Oct 2026 merger)
    "0x940181a94a35a4569e4529a3cdfb74e38fd98631": ("AERO (legacy)", 18),
    "0xd9aaec86b65d86f6a7b5b1b0c42ffa531710b6ca": ("USDbC", 6),
    "0x60a3e35cc302bfa44cb288bc5a4f316fdb1adb42": ("EURC", 6),
    "0x50c5725949a6f0c72e6c4a641f24049a917db0cb": ("DAI", 18),
    "0x2ae3f1ec7f1f5012cfeab0185bfc7aa3cf0dec22": ("cbETH", 18),
    "0xc1cba3fcea344f92d9239c08c0568f6f2f0ee452": ("wstETH", 18),
}
_lock = threading.Lock()
_meta: dict[str, tuple[str, int]] = dict(KNOWN)
_prices: dict[str, tuple[float, float]] = {}  # address -> (price, when)


def setting(name: str, default: float) -> float:
    """A number from the environment; the default when it's unset, empty (templates fill empty inputs
    with "") or not a number."""
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


class RpcError(Exception):
    pass


def rpcs() -> list[str]:
    own = [u.strip() for u in (os.environ.get("RPC_URL") or os.environ.get("BASE_RPC_URL") or "").split(",") if u.strip()]
    return own + [u for u in NETWORKS[network()]["rpcs"] if u not in own]


def rpc(method: str, params: list, tries: int = 3):
    """One JSON-RPC call: each RPC in turn, backing off when one says it's busy."""
    last = None
    for attempt in range(tries):
        for url in rpcs():
            try:
                r = requests.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=20)
                j = r.json()
            except (requests.RequestException, ValueError) as e:
                last = f"{url}: {type(e).__name__}"
                continue
            if "error" in j:
                msg = str(j["error"].get("message", j["error"]))
                # A revert is an answer, not an outage: don't try it elsewhere.
                if "revert" in msg.lower() or j["error"].get("code") == 3:
                    raise RpcError(msg)
                last = f"{url}: {msg}"
                continue
            return j.get("result")
        time.sleep(0.6 * (attempt + 1))
    raise RpcError(last or "no RPC answered")


def selector(signature: str) -> bytes:
    return keccak(text=signature)[:4]


def _types(signature: str) -> list[str]:
    inner = signature[signature.index("(") + 1 : signature.rindex(")")]
    out, depth, cur = [], 0, ""
    for ch in inner:
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
            continue
        depth += ch == "("
        depth -= ch == ")"
        cur += ch
    if cur:
        out.append(cur)
    return out


def calldata(signature: str, *args) -> str:
    """'balanceOf(address)', '0x…' -> 0x-prefixed calldata."""
    return "0x" + (selector(signature) + encode(_types(signature), list(args))).hex()


def call(to: str, data: str, block: str = "latest", sender: str | None = None) -> bytes:
    tx = {"to": to, "data": data}
    if sender:
        tx["from"] = sender
    return bytes.fromhex((rpc("eth_call", [tx, block]) or "0x")[2:])


def read(to: str, signature: str, returns: list[str], *args, block: str = "latest"):
    """Call a view function and decode it: read(token, 'decimals()', ['uint8'])[0]."""
    return decode(returns, call(to, calldata(signature, *args), block))


def multicall(calls: list[tuple[str, str]], chunk: int = 150) -> list[bytes | None]:
    """Many eth_calls in a few requests (Multicall3.aggregate3). A failed call comes back as None."""
    out: list[bytes | None] = []
    sig = "aggregate3((address,bool,bytes)[])"
    for i in range(0, len(calls), chunk):
        part = [(to_checksum_address(t), True, bytes.fromhex(d[2:])) for t, d in calls[i : i + chunk]]
        raw = call(MULTICALL3, "0x" + (selector(sig) + encode(["(address,bool,bytes)[]"], [part])).hex())
        for ok, data in decode(["(bool,bytes)[]"], raw)[0]:
            out.append(data if ok else None)
    return out


def multiread(items: list[tuple[str, str, list[str], tuple]]) -> list[tuple | None]:
    """[(to, signature, returns, args)] -> decoded results (None where a call failed)."""
    raws = multicall([(to, calldata(sig, *args)) for to, sig, _, args in items])
    out = []
    for (_, _, returns, _), raw in zip(items, raws):
        try:
            out.append(decode(returns, raw) if raw else None)
        except Exception:  # noqa: BLE001 - a contract that answered something else: treat as failed
            out.append(None)
    return out


def block_number() -> int:
    return int(rpc("eth_blockNumber", []), 16)


def eth_balance(address: str, block: str = "latest") -> int:
    return int(rpc("eth_getBalance", [address, block]), 16)


def logs(address: str | list | None, topics: list, start: int, end: int, step: int = 2000) -> list[dict]:
    """eth_getLogs in chunks (public RPCs cap the range), halving the chunk when one is refused."""
    out, lo = [], start
    while lo <= end:
        hi = min(end, lo + step - 1)
        flt = {"fromBlock": hex(lo), "toBlock": hex(hi), "topics": topics}
        if address:
            flt["address"] = address
        try:
            out += rpc("eth_getLogs", [flt]) or []
        except RpcError:
            if step <= 50:
                raise
            step //= 2
            continue
        lo = hi + 1
    return out


def topic_address(address: str) -> str:
    return "0x" + "0" * 24 + address.lower()[2:]


def address_of(word: str) -> str:
    return to_checksum_address("0x" + word[-40:])


def tokens(addresses: list[str]) -> dict[str, tuple[str, int]]:
    """{address: (symbol, decimals)}, looked up once each."""
    want = [a.lower() for a in addresses if a.lower() not in _meta]
    if want:
        got = multiread([(a, "symbol()", ["string"], ()) for a in want] + [(a, "decimals()", ["uint8"], ()) for a in want])
        for i, a in enumerate(want):
            sym, dec = got[i], got[len(want) + i]
            _meta[a] = ((sym[0] if sym else a[:6] + "…")[:16], int(dec[0]) if dec else 18)
    return {a.lower(): _meta[a.lower()] for a in addresses}


def prices(addresses: list[str], max_age: float = 120) -> dict[str, float]:
    """USD prices from DefiLlama (no key). Unknown tokens are left out."""
    now = time.time()
    want = sorted({a.lower() for a in addresses if a and (a.lower() not in _prices or now - _prices[a.lower()][1] > max_age)})
    for i in range(0, len(want), 60):
        part = want[i : i + 60]
        try:
            r = requests.get("https://coins.llama.fi/prices/current/" + ",".join(f"base:{a}" for a in part), timeout=15)
            coins = r.json().get("coins", {})
        except (requests.RequestException, ValueError):
            continue
        with _lock:
            for key, c in coins.items():
                _prices[key.split(":", 1)[1].lower()] = (float(c["price"]), now)
    return {a.lower(): _prices[a.lower()][0] for a in addresses if a and a.lower() in _prices}


def eth_usd() -> float | None:
    return prices([KNOWN_WETH]).get(KNOWN_WETH)


KNOWN_WETH = "0x4200000000000000000000000000000000000006"


def units(amount: int, decimals: int) -> float:
    return amount / 10**decimals


def short(address: str) -> str:
    return f"{address[:6]}…{address[-4:]}"


def is_address(text: str) -> bool:
    return bool(ADDRESS.match(text or ""))
