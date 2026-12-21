"""Base Keeper: runs a protocol's upkeep and scheduled calls on Base, simulating every one first.

Two kinds of job:
  - Upkeeps: contracts with the Chainlink-compatible checkUpkeep(bytes) / performUpkeep(bytes). Each run
    asks checkUpkeep; when it says yes, the keeper simulates performUpkeep and sends it.
  - Scheduled calls: any function on any contract, every N minutes (harvest, distribute, accrue…).

Every transaction is simulated against the live chain before it's sent, and only ever goes to the
contracts you list. It starts in dry run: it checks and simulates everything and reports what it
would send. It only sends with LIVE=1 and a funded keeper key.

  UPKEEPS            upkeep contracts, comma-separated (CHECK_DATA: optional hex passed to checkUpkeep)
  CALLS              scheduled calls, JSON: [{"label": "…", "to": "0x…", "signature": "harvest()", "args": [], "everyMinutes": 60}]
  LIVE=1 + KEEPER_PRIVATE_KEY   send for real (a dedicated key holding only gas money)
  MAX_GAS_GWEI       never pay more than this per gas (default 1)
  MAX_TX_PER_HOUR    default 12
  LOW_BALANCE_ETH    alert when the keeper's ETH falls below this (default 0.002)
  NETWORK            base (default) or base-sepolia
  CHECK_EVERY_MINUTES  default 2
"""
from __future__ import annotations

import html
import json
import os
import threading
import time

from eth_abi import decode

import kit_chain as chain
import kit_notify as notify
from kit_web import Agent, ago, table

_lock = threading.Lock()
STATE: dict = {"jobs": {}, "sent": [], "lastDue": {}}
MORPHO = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"
# Shown in dry run when no jobs are set: accrue interest on Morpho's cbBTC/USDC market (anyone may call it).
EXAMPLE = [{"label": "Example: accrue interest on Morpho cbBTC/USDC", "to": MORPHO, "signature": "accrueInterest((address,address,address,address,uint256))",
            "args": [["0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf", "0x663BECd10daE6C4A3Dcd89F1d76c1174199639B9", "0x46415998764C29aB2a25CbeA6254146D50D22687", 860000000000000000]],
            "everyMinutes": 60}]


def live() -> bool:
    return os.environ.get("LIVE") == "1" and bool(os.environ.get("KEEPER_PRIVATE_KEY"))


def account():
    from eth_account import Account

    return Account.from_key(os.environ["KEEPER_PRIVATE_KEY"])


def keeper_address() -> str:
    if os.environ.get("KEEPER_PRIVATE_KEY"):
        return account().address
    return os.environ.get("KEEPER_ADDRESS") or "0x000000000000000000000000000000000000dEaD"


def upkeeps() -> list[str]:
    return [u.strip() for u in (os.environ.get("UPKEEPS") or "").split(",") if chain.is_address(u.strip())]


def calls() -> list[dict]:
    raw = os.environ.get("CALLS") or ""
    if not raw.strip():
        return [] if upkeeps() or live() else EXAMPLE
    jobs = json.loads(raw)
    for j in jobs:
        if not chain.is_address(j.get("to", "")) or "(" not in j.get("signature", ""):
            raise ValueError(f"Bad job in CALLS: {j}")
    return jobs


def targets() -> set[str]:
    """The only contracts the keeper will ever send to."""
    return {u.lower() for u in upkeeps()} | {c["to"].lower() for c in calls()}


# ------------------------------------------------------------------ simulate and send
def simulate(to: str, data: str) -> dict:
    """Run it against the live chain as the keeper: does it succeed, and what gas does it need?"""
    sender = keeper_address()
    try:
        chain.call(to, data, sender=sender)
        gas = int(chain.rpc("eth_estimateGas", [{"from": sender, "to": to, "data": data}]), 16)
        return {"ok": True, "gas": gas}
    except chain.RpcError as e:
        return {"ok": False, "error": str(e)[:200]}


def sent_last_hour() -> int:
    cut = time.time() - 3600
    return len([s for s in STATE["sent"] if s["at"] > cut])


def send(label: str, to: str, data: str, sim: dict) -> dict:
    """Send one simulated transaction, inside the keeper's limits."""
    if to.lower() not in targets():
        return {"refused": "not one of the configured contracts"}
    if sent_last_hour() >= int(chain.setting("MAX_TX_PER_HOUR", 12)):
        return {"refused": f"already {sent_last_hour()} transactions this hour"}
    base_fee = int(chain.rpc("eth_getBlockByNumber", ["latest", False])["baseFeePerGas"], 16)
    tip = int(chain.rpc("eth_maxPriorityFeePerGas", []), 16)
    cap = int(chain.setting("MAX_GAS_GWEI", 1) * 1e9)
    max_fee = min(base_fee * 2 + tip, cap)
    if base_fee + tip > cap:
        return {"refused": f"gas is {(base_fee + tip) / 1e9:.4f} gwei, over the {cap / 1e9:g} gwei cap"}
    acct = account()
    nonce = int(chain.rpc("eth_getTransactionCount", [acct.address, "pending"]), 16)
    tx = {"chainId": chain.chain_id(), "nonce": nonce, "to": chain.to_checksum_address(to), "data": data, "value": 0, "gas": int(sim["gas"] * 1.2) + 10_000,
          "maxFeePerGas": max_fee, "maxPriorityFeePerGas": min(tip, max_fee), "type": 2}
    signed = acct.sign_transaction(tx)
    raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
    h = chain.rpc("eth_sendRawTransaction", ["0x" + raw.hex().removeprefix("0x")])
    STATE["sent"].append({"at": time.time(), "label": label, "tx": h})
    return {"tx": h}


def act(label: str, to: str, data: str, why: str) -> dict:
    sim = simulate(to, data)
    if not sim["ok"]:
        return {"simulated": False, "error": sim["error"]}
    if not live():
        notify.send(f"Dry run: {label} is due ({why}). Simulated OK, {sim['gas']:,} gas. Nothing was sent.", cast=False, kind="dry-run")
        return {"simulated": True, "gas": sim["gas"]}
    out = send(label, to, data, sim)
    if out.get("tx"):
        notify.send(f"Kept: {label} ({why}). {chain.explorer()}/tx/{out['tx']}", cast=False, kind="sent")
    else:
        notify.send(f"Didn't send {label}: {out['refused']}.", cast=False, kind="refused")
    return {"simulated": True, "gas": sim["gas"], **out}


def check_upkeep(target: str, check_data: str = "0x") -> dict:
    """Ask an upkeep contract whether it needs work and simulate the work."""
    raw = chain.call(target, chain.calldata("checkUpkeep(bytes)", bytes.fromhex(check_data.removeprefix("0x"))), sender=keeper_address())
    needed, perform = decode(["bool", "bytes"], raw)
    out = {"target": target, "needed": needed, "performData": "0x" + perform.hex()}
    if needed:
        out["simulation"] = simulate(target, chain.calldata("performUpkeep(bytes)", perform))
    return out


def run() -> None:
    now = time.time()
    check_data = os.environ.get("CHECK_DATA") or "0x"
    for u in upkeeps():
        try:
            r = check_upkeep(u, check_data)
        except (chain.RpcError, ValueError) as e:
            r = {"target": u, "error": str(e)[:200]}
        if r.get("needed") and r.get("simulation", {}).get("ok"):
            r.update(act(f"Upkeep {chain.short(u)}", u, chain.calldata("performUpkeep(bytes)", bytes.fromhex(r["performData"][2:])), "checkUpkeep said yes"))
        with _lock:
            STATE["jobs"][u.lower()] = {**r, "label": f"Upkeep {chain.short(u)}", "kind": "upkeep", "at": now}
    for j in calls():
        key = (j["to"] + j["signature"]).lower()
        due = now - STATE["lastDue"].get(key, 0) >= float(j.get("everyMinutes", 60)) * 60
        if not due:
            continue
        data = chain.calldata(j["signature"], *j.get("args", []))
        r = act(j["label"], j["to"], data, f"every {j.get('everyMinutes', 60)} minutes")
        with _lock:
            STATE["lastDue"][key] = now
            STATE["jobs"][key] = {**r, "label": j["label"], "kind": "scheduled", "target": j["to"], "at": now, "everyMinutes": j.get("everyMinutes", 60)}
    if live():
        bal = chain.eth_balance(keeper_address()) / 1e18
        if bal < chain.setting("LOW_BALANCE_ETH", 0.002):
            notify.send(f"The keeper {chain.short(keeper_address())} has {bal:.5f} ETH left for gas. Top it up.", cast=False, kind="low-balance")


# ------------------------------------------------------------------ the agent
agent = Agent("Base Keeper", "Runs a protocol's upkeeps and scheduled calls on Base, simulating every transaction first.", "Built for Base")


def api_check(path: str, query: dict):
    target = query.get("target", "")
    if not chain.is_address(target):
        return 400, {"error": "Pass target=0x… (a contract with checkUpkeep(bytes))"}
    try:
        return 200, check_upkeep(target, query.get("data") or "0x")
    except chain.RpcError as e:
        return 200, {"target": target, "error": f"checkUpkeep reverted or isn't there: {str(e)[:160]}"}


agent.get("/api/check", api_check, paid="/api/check?target=0x… : does this upkeep need work now? Its performData and a simulation of the work")
agent.tool("check_upkeep", "Ask any Base contract with checkUpkeep(bytes) whether it needs work now, and simulate performUpkeep.", {"target": {"type": "string"}, "check_data": {"type": "string"}}, ["target"],
           lambda target, check_data="0x": check_upkeep(target, check_data) if chain.is_address(target) else {"error": "target must be a 0x address"})
agent.tool("simulate_call", "Simulate any call on Base as the keeper: does it succeed and how much gas.", {"to": {"type": "string"}, "data": {"type": "string"}}, ["to", "data"],
           lambda to, data: simulate(to, data) if chain.is_address(to) else {"error": "to must be a 0x address"})


def page() -> str:
    with _lock:
        jobs = sorted(STATE["jobs"].values(), key=lambda j: j["label"])
    rows = []
    for j in jobs:
        if j.get("error") and not j.get("simulated"):
            state = f"<span class=bad>Fails</span><div class=sub>{html.escape(j['error'])}</div>"
        elif j.get("tx"):
            state = f"<a href='{chain.explorer()}/tx/{html.escape(j['tx'])}'>Sent</a>"
        elif j.get("refused"):
            state = f"<span class=warn>Held</span><div class=sub>{html.escape(j['refused'])}</div>"
        elif j.get("kind") == "upkeep" and not j.get("needed"):
            state = "<span class=ok>Nothing to do</span>"
        else:
            state = f"<span class=ok>Simulated OK</span><div class=sub>{j.get('gas', 0):,} gas{'' if live() else ' · dry run, not sent'}</div>"
        rows.append([html.escape(j["label"]), html.escape(j.get("kind", "")), state, ago(j.get("at"))])
    mode = "<span class=pill style='color:var(--bad)'>LIVE: sends transactions</span>" if live() else "<span class=pill>DRY RUN: checks and simulates, sends nothing</span>"
    try:
        who = keeper_address()
        bal = f"{chain.eth_balance(who) / 1e18:.5f} ETH" if os.environ.get("KEEPER_PRIVATE_KEY") else "no key set"
    except chain.RpcError:
        who, bal = keeper_address(), "—"
    example = "<p class=note>No jobs set, so it runs an example: accruing interest on a Morpho market, which anyone may call. Set UPKEEPS or CALLS to run yours.</p>" if calls() == EXAMPLE else ""
    return agent.shell(
        f"<p>{mode} Keeper {chain.short(who)} · {bal} · {chain.network()}</p>{example}"
        f"<section><h2>Jobs</h2>{table(['Job', 'Kind', 'Last result', 'Checked'], rows) if rows else '<p class=empty>Checking the jobs…</p>'}</section>"
        f"<section><h2>Live</h2>{agent.feed_html()}</section>"
    )


if __name__ == "__main__":
    agent.every(chain.setting("CHECK_EVERY_MINUTES", 2), run)
    agent.serve(page)
