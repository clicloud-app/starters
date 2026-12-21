"""A second agent that buys the scout's data, so you can watch one agent pay another on screen.

It calls the scout's paid routes on a loop. CLI answers 402 with an x402 challenge; this signs a USDC
payment on Base (an EIP-3009 transferWithAuthorization, nothing is sent until CLI settles it) and
sends the call again with it. Each paid call shows up on the scout's page within seconds.

    PAYER_KEY=0x…  SCOUT_URL=https://your-scout.clicloud.dev  python buyer_agent.py

Settings:
  PAYER_KEY         private key of a wallet holding a little USDC on Base. Use a fresh wallet with a
                    few dollars in it, never one that holds anything else. It's read from the
                    environment only, never printed or saved.
  SCOUT_URL         the scout's address
  EVERY_SECONDS     time between calls (default 20)
  MAX_SPEND_USDC    stops once it has paid this much in total (default 1.00)
  CALLS             how many calls before stopping (default: until MAX_SPEND_USDC)
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import sys
import time

import requests
from eth_account import Account
from eth_account.messages import encode_typed_data

TYPES = {
    "EIP712Domain": [
        {"name": "name", "type": "string"},
        {"name": "version", "type": "string"},
        {"name": "chainId", "type": "uint256"},
        {"name": "verifyingContract", "type": "address"},
    ],
    "TransferWithAuthorization": [
        {"name": "from", "type": "address"},
        {"name": "to", "type": "address"},
        {"name": "value", "type": "uint256"},
        {"name": "validAfter", "type": "uint256"},
        {"name": "validBefore", "type": "uint256"},
        {"name": "nonce", "type": "bytes32"},
    ],
}


def challenge(r: requests.Response) -> dict:
    """The 402's payment requirements: from the body, or the PAYMENT-REQUIRED header."""
    try:
        body = r.json()
        if body.get("accepts"):
            return body
    except ValueError:
        pass
    raw = r.headers.get("payment-required")
    if not raw:
        raise RuntimeError(f"402 without a payment challenge: {r.text[:200]}")
    return json.loads(base64.b64decode(raw))


def pick(req: dict) -> dict:
    """The Base USDC option (eip155:8453), or the first EVM one."""
    evm = [a for a in req["accepts"] if a.get("network", "").startswith("eip155:")]
    if not evm:
        raise RuntimeError("No EVM payment option offered: this agent pays on Base.")
    return next((a for a in evm if a["network"] == "eip155:8453"), evm[0])


def sign(account, option: dict, now: int | None = None) -> str:
    """The PAYMENT-SIGNATURE header value for one option."""
    now = int(time.time()) if now is None else now
    auth = {
        "from": account.address,
        "to": option["payTo"],
        "value": int(option["amount"]),
        "validAfter": now - 60,
        "validBefore": now + int(option.get("maxTimeoutSeconds") or 120),
        "nonce": "0x" + secrets.token_hex(32),
    }
    extra = option.get("extra") or {}
    message = {
        "types": TYPES,
        "primaryType": "TransferWithAuthorization",
        "domain": {"name": extra.get("name", "USD Coin"), "version": extra.get("version", "2"), "chainId": int(option["network"].split(":")[1]), "verifyingContract": option["asset"]},
        "message": auth,
    }
    sig = account.sign_message(encode_typed_data(full_message=message)).signature.hex()
    payload = {
        "x402Version": 2,
        "accepted": option,
        "payload": {"signature": sig if sig.startswith("0x") else "0x" + sig, "authorization": {k: str(v) for k, v in auth.items()}},
    }
    return base64.b64encode(json.dumps(payload).encode()).decode()


def buy(session: requests.Session, account, url: str, budget_left: int) -> tuple[int, dict | None]:
    """One paid call. Returns (micro-USDC paid, the JSON it bought)."""
    r = session.get(url, timeout=60)
    if r.status_code != 402:
        r.raise_for_status()
        return 0, r.json()
    option = pick(challenge(r))
    price = int(option["amount"])
    if price > budget_left:
        raise SystemExit(f"Stopping: the next call costs ${price / 1e6:.4f} and the budget has ${budget_left / 1e6:.4f} left.")
    r = session.get(url, headers={"PAYMENT-SIGNATURE": sign(account, option)}, timeout=60)
    if r.status_code >= 300:
        raise RuntimeError(f"Payment refused ({r.status_code}): {r.text[:300]}")
    return price, r.json()


def main() -> None:
    key, base = os.environ.get("PAYER_KEY"), (os.environ.get("SCOUT_URL") or "").rstrip("/")
    if not key or not base:
        sys.exit("Set PAYER_KEY (a small, fresh wallet with USDC on Base) and SCOUT_URL (the scout's address).")
    account = Account.from_key(key)
    every = float(os.environ.get("EVERY_SECONDS") or 20)
    budget = int(float(os.environ.get("MAX_SPEND_USDC") or 1) * 1_000_000)
    calls = int(os.environ.get("CALLS") or 0)
    spent, n = 0, 0
    session = requests.Session()
    print(f"Buyer agent {account.address[:6]}…{account.address[-4:]} buying from {base}, up to ${budget / 1e6:.2f}.", flush=True)
    pool = None
    while not calls or n < calls:
        # Ask what a trading agent would: the best pools, then a closer look at one of them.
        url = f"{base}/api/pools/{pool}" if pool and n % 2 else f"{base}/api/opportunities?limit=3"
        try:
            paid, data = buy(session, account, url, budget - spent)
        except SystemExit:
            raise
        except Exception as e:  # noqa: BLE001 - keep going; the next call may work
            print(f"Call failed: {e}", flush=True)
            time.sleep(every)
            continue
        spent, n = spent + paid, n + 1
        if data and data.get("pools"):
            pool = data["pools"][0].get("address")
            top = ", ".join(f"{p['symbol']} {p['apr']:,.0f}%" for p in data["pools"][:3])
            print(f"#{n} paid ${paid / 1e6:.4f} for the top pools: {top}", flush=True)
        else:
            print(f"#{n} paid ${paid / 1e6:.4f} for {url.rsplit('/', 1)[-1]}: TVL {data.get('tvl', 0):,.0f}" if data else f"#{n} paid ${paid / 1e6:.4f}", flush=True)
        time.sleep(every)
    print(f"Done: {n} calls, ${spent / 1e6:.4f} paid.", flush=True)


if __name__ == "__main__":
    main()
