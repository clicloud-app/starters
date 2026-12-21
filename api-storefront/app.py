"""API Storefront: sell any API, or this one's live Base data, per call in USDC over x402.

CLI does the charging: the template turns on paid routes for /api/* (and MCP tools at /mcp), so an
unpaid call gets a 402 with the price and a paid one reaches this app. The app forwards it to your
API, adds your API's secret on the way, and shows what it has earned against what it costs to host.

  UPSTREAM_URL      your API's base URL (https://api.example.com). Empty: serve the built-in Base data.
  UPSTREAM_HEADER   optional, secret: a header added to every forwarded call ("Authorization: Bearer …")
  ENDPOINTS         optional: what you sell, one per line or ";"-separated as path|description
  STORE_NAME        the page's title (default "API Storefront")
  RPC_URL           optional: your Base RPC, for the built-in data
"""
from __future__ import annotations

import collections
import html
import os
import threading
import time
from urllib.parse import urlencode

import requests

import kit_chain as chain
from kit_web import Agent, ago, table

served = collections.Counter()
recent: collections.deque = collections.deque(maxlen=20)
_lock = threading.Lock()

BUILTIN = [
    ("/api/base/gas", "Base gas price now, in gwei, and what a swap costs in dollars"),
    ("/api/base/prices?tokens=0x…,0x…", "USD prices for Base tokens (up to 60 at once)"),
    ("/api/base/token/0x…", "A Base token's symbol, decimals, supply and USD price"),
    ("/api/base/block", "The latest Base block: number, time, base fee"),
]


def endpoints() -> list[tuple[str, str]]:
    raw = (os.environ.get("ENDPOINTS") or "").replace("\n", ";")
    mine = [tuple((p.split("|", 1) + [""])[:2]) for p in raw.split(";") if p.strip()]
    mine = [(p.strip() if p.strip().startswith("/api") else "/api" + ("" if p.strip().startswith("/") else "/") + p.strip(), d.strip()) for p, d in mine]
    return mine if os.environ.get("UPSTREAM_URL") else mine + BUILTIN


def key(path: str) -> str:
    """Count calls per listed endpoint: /api/base/token/0xabc… is the /api/base/token/0x… endpoint."""
    for p, _ in endpoints():
        base = p.split("?")[0]
        if path == base or (base.endswith("0x…") and path.startswith(base[:-3])):
            return base
    return path


def note(path: str):
    path = key(path)
    with _lock:
        served[path] += 1
        recent.appendleft((time.time(), path))


# ------------------------------------------------------------------ the built-in Base data
def gas() -> dict:
    price = int(chain.rpc("eth_gasPrice", []), 16)
    eth = chain.eth_usd() or 0
    swap_gas = 180_000
    return {"gasPriceGwei": round(price / 1e9, 6), "swapCostUsd": round(price * swap_gas / 1e18 * eth, 6), "ethUsd": eth, "at": int(time.time())}


def block() -> dict:
    b = chain.rpc("eth_getBlockByNumber", ["latest", False])
    return {"number": int(b["number"], 16), "time": int(b["timestamp"], 16), "baseFeeGwei": round(int(b.get("baseFeePerGas", "0x0"), 16) / 1e9, 6), "transactions": len(b.get("transactions", []))}


def prices(tokens: str) -> tuple[int, dict]:
    addrs = [t.strip() for t in tokens.split(",") if t.strip()]
    if not addrs or len(addrs) > 60 or not all(chain.is_address(a) for a in addrs):
        return 400, {"error": "Pass tokens=0x…,0x… (1 to 60 Base token addresses)"}
    p = chain.prices(addrs)
    meta = chain.tokens(addrs)
    return 200, {"prices": [{"address": a, "symbol": meta[a.lower()][0], "usd": p.get(a.lower())} for a in addrs], "source": "DefiLlama"}


def token(address: str) -> tuple[int, dict]:
    if not chain.is_address(address):
        return 400, {"error": "Use /api/base/token/0x… with a Base token address"}
    meta = chain.tokens([address])[address.lower()]
    supply = chain.multiread([(address, "totalSupply()", ["uint256"], ())])[0]
    price = chain.prices([address]).get(address.lower())
    total = supply[0] / 10 ** meta[1] if supply else None
    return 200, {"address": address, "symbol": meta[0], "decimals": meta[1], "totalSupply": total, "usd": price, "fdvUsd": total * price if total and price else None}


# ------------------------------------------------------------------ forwarding
def forward(path: str, query: dict) -> tuple[int, object]:
    base = os.environ["UPSTREAM_URL"].rstrip("/")
    url = base + path[len("/api") :] + (("?" + urlencode(query)) if query else "")
    headers = {"accept": "application/json"}
    h = os.environ.get("UPSTREAM_HEADER", "")
    if ":" in h:
        k, v = h.split(":", 1)
        headers[k.strip()] = v.strip()
    r = requests.get(url, headers=headers, timeout=30)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"body": r.text[:20000], "contentType": r.headers.get("content-type")}


def api(path: str, query: dict) -> tuple[int, object]:
    if os.environ.get("UPSTREAM_URL"):
        code, data = forward(path, query)
    elif path == "/api/base/gas":
        code, data = 200, gas()
    elif path == "/api/base/block":
        code, data = 200, block()
    elif path == "/api/base/prices":
        code, data = prices(query.get("tokens", ""))
    elif path.startswith("/api/base/token/"):
        code, data = token(path.rsplit("/", 1)[-1])
    else:
        return 404, {"error": "Not found", "endpoints": [p for p, _ in endpoints()]}
    if code < 400:
        note(path)
    return code, data


# ------------------------------------------------------------------ the agent
agent = Agent(os.environ.get("STORE_NAME") or "API Storefront", "Sells an API per call in USDC over x402 on CLI. No accounts, no API keys for buyers.", "Built for Base · x402")
agent.get("/api/*", api)
agent.tool("call_api", "Call one of this storefront's endpoints: path like /api/base/gas, query as an object.", {"path": {"type": "string"}, "query": {"type": "object"}}, ["path"],
           lambda path, query=None: (lambda r: r[1] if r[0] < 400 else {"error": str(r[1])})(api(path if path.startswith("/api") else "/api" + path, query or {})))
if not os.environ.get("UPSTREAM_URL"):
    agent.tool("base_gas", "Base gas price now and what a swap costs in dollars.", {}, [], gas)
    agent.tool("base_prices", "USD prices for up to 60 Base tokens.", {"tokens": {"type": "string", "description": "Comma-separated 0x addresses"}}, ["tokens"],
               lambda tokens: (lambda r: r[1])(prices(tokens)))


def page() -> str:
    eps = endpoints()
    rows = [[f"<code>GET {html.escape(p)}</code>", html.escape(d), f"{served.get(p.split('?')[0], 0):,}"] for p, d in eps]
    host = os.environ.get("CLI_PUBLIC_URL") or ""
    first = eps[0][0].split("?")[0] if eps else "/api/base/gas"
    how = (
        "<section><h2>How a buyer pays</h2><p class=note>1. Call an endpoint: it answers <b>402 Payment Required</b> with the price and where to pay (USDC on Base or Solana). "
        "2. Sign the payment (x402 \"exact\": an EIP-3009 authorization) and call again with the <code>PAYMENT-SIGNATURE</code> header. 3. Get the data. "
        "The money lands as this project's CLI credit, which pays its hosting.</p>"
        f"<p class=note>Try it: <code>curl -i {html.escape(host)}{html.escape(first)}</code></p></section>"
    )
    with _lock:
        last = list(recent)[:8]
    calls = "".join(f"<li><time>{ago(t)}</time><span><code>{html.escape(p)}</code></span></li>" for t, p in last) or "<li class=empty>Paid calls show up here as they arrive.</li>"
    src = f"Forwards to <code>{html.escape(os.environ['UPSTREAM_URL'])}</code>." if os.environ.get("UPSTREAM_URL") else "Serving live Base data (gas, prices, tokens, blocks) until you point it at your own API with UPSTREAM_URL."
    body = (
        f"<p class=note>{src}</p><section><h2>What it sells</h2>{table(['Endpoint', 'Returns', 'Paid calls'], rows, {2})}</section>"
        f"{how}<section><h2>Paid calls</h2><ul class=feed>{calls}</ul></section>"
    )
    return agent.shell(body)


if __name__ == "__main__":
    agent.serve(page)
