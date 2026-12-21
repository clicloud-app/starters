"""A small MCP server (Streamable HTTP, JSON responses) so other agents can pay per tool call.

CLI's MCP gateway sits in front: it charges callers over x402 and forwards paid calls here with the
header X-CLI-MCP-Gateway set to CLI_MCP_SECRET. Requests without it are refused, so nobody can skip
the gateway and call the tools for free.
"""
from __future__ import annotations

import json
import os
import re

PROTOCOL = "2025-06-18"
ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")

TOOLS = [
    {
        "name": "aerodrome_top_pools",
        "description": "The best Aerodrome pools on Base right now, by APR, TVL, volume or emissions, ignoring pools with little liquidity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sort": {"type": "string", "enum": ["apr", "tvl", "volume", "emissions"], "default": "apr"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                "min_tvl": {"type": "number", "minimum": 0, "default": 50000, "description": "Skip pools with less liquidity than this, in dollars."},
            },
        },
    },
    {
        "name": "aero_allocation",
        "description": "Where allocating sAERO on Aero earns most: pools whose share of operator fees is above their share of AERO rewards, and Aero's overall allocation error.",
        "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}}},
    },
    {
        "name": "aerodrome_pool",
        "description": "One Aerodrome pool's TVL, APR, volume, fee and emissions, by its address.",
        "inputSchema": {"type": "object", "properties": {"address": {"type": "string", "description": "The pool's 0x address."}}, "required": ["address"]},
    },
    {
        "name": "aerodrome_wallet_positions",
        "description": "A Base wallet's Aerodrome positions: value, whether concentrated positions are in range, unclaimed fees and emissions.",
        "inputSchema": {"type": "object", "properties": {"wallet": {"type": "string", "description": "A 0x address on Base."}}, "required": ["wallet"]},
    },
]


def authorized(headers) -> bool:
    secret = os.environ.get("CLI_MCP_SECRET")
    return bool(secret) and headers.get("X-CLI-MCP-Gateway") == secret


def handle(message: dict, tools) -> dict | None:
    """One JSON-RPC message. `tools` provides top_pools(sort, limit, min_tvl), pool(address), wallet(address)."""
    mid, method, params = message.get("id"), message.get("method"), message.get("params") or {}
    if mid is None:  # a notification (notifications/initialized): nothing to answer
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code, text):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

    if method == "initialize":
        return ok({"protocolVersion": PROTOCOL, "capabilities": {"tools": {}}, "serverInfo": {"name": "aerodrome-scout", "version": "1.0.0"}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method != "tools/call":
        return err(-32601, f"Unknown method {method}")

    name, args = params.get("name"), params.get("arguments") or {}
    try:
        if name == "aerodrome_top_pools":
            data = tools.top_pools(str(args.get("sort", "apr")), int(args.get("limit", 10)), float(args.get("min_tvl", 50_000)))
        elif name == "aero_allocation":
            data = tools.allocation(int(args.get("limit", 10)))
        elif name == "aerodrome_pool":
            addr = str(args.get("address", ""))
            if not ADDRESS.match(addr):
                return ok(_text({"error": "address must be a 0x pool address"}, error=True))
            data = tools.pool(addr)
            if data is None:
                return ok(_text({"error": "No Aerodrome pool at that address"}, error=True))
        elif name == "aerodrome_wallet_positions":
            wallet = str(args.get("wallet", ""))
            if not ADDRESS.match(wallet):
                return ok(_text({"error": "wallet must be a 0x address"}, error=True))
            data = tools.wallet(wallet)
        else:
            return err(-32602, f"Unknown tool {name}")
    except Exception as e:  # noqa: BLE001 - report it to the caller as a tool error, keep serving
        return ok(_text({"error": f"{type(e).__name__}: {e}"}, error=True))
    return ok(_text(data))


def _text(data, error: bool = False) -> dict:
    out = {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data if isinstance(data, dict) else {"items": data}}
    if error:
        out["isError"] = True
    return out
