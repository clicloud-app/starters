"""Guarded Trader: a trading agent on Base whose every trade goes through hard limits first.

It runs a simple strategy (keep a target split between USDC and WETH, or buy WETH on a schedule) and
sends each trade it wants through the guard: allowed tokens only, a cap per trade, a cap per day, a
cap on trades per day, a price check against an independent price, and a kill switch. Trades that
pass are executed with a Coinbase CDP server wallet; trades that don't are blocked and reported.

It starts in dry run: real prices, a paper portfolio, every decision and every block shown, nothing
sent. It only trades for real with LIVE=1 and CDP keys.

  STRATEGY           rebalance (default) or dca
  TARGET_ETH_PCT     rebalance: the share to keep in WETH (default 50)
  DRIFT_PCT          rebalance: trade when the split is off by this much (default 5)
  DCA_USD, DCA_EVERY_HOURS   dca: buy this much WETH every so often (default 25 every 24)
  MAX_TRADE_USD      the most one trade may move (default 50)
  MAX_DAILY_USD      the most all trades may move in a UTC day (default 200)
  MAX_TRADES_PER_DAY default 6
  MAX_SLIPPAGE_BPS   refuse quotes worse than this vs the independent price (default 100 = 1%)
  ADMIN_KEY          secret: lets you pause and resume from the API (POST /api/pause, /api/resume)
  PAUSED=1           start paused
  Dry run: PAPER_USDC (default 1000), PAPER_WETH (default 0), or WATCH_ADDRESS to plan from a real wallet's balances
  Live: LIVE=1, CDP_API_KEY_ID, CDP_API_KEY_SECRET, CDP_WALLET_SECRET, CDP_ACCOUNT_NAME (default guarded-trader)
"""
from __future__ import annotations

import asyncio
import html
import json
import os
import threading
import time
from pathlib import Path

import kit_chain as chain
import kit_notify as notify
from kit_web import Agent, ago, table, usd

USDC, WETH = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "0x4200000000000000000000000000000000000006"
ALLOWED = {USDC.lower(): ("USDC", 6), WETH.lower(): ("WETH", 18)}
PERMIT2 = "0x000000000022D473030F116dDEE9F6B43aC78BA3"
DATA = Path("/data") if Path("/data").is_dir() else Path(__file__).parent / ".data"
_lock = threading.Lock()


def env_f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def live() -> bool:
    return os.environ.get("LIVE") == "1" and all(os.environ.get(k) for k in ("CDP_API_KEY_ID", "CDP_API_KEY_SECRET", "CDP_WALLET_SECRET"))


def limits() -> dict:
    return {
        "maxTradeUsd": env_f("MAX_TRADE_USD", 50), "maxDailyUsd": env_f("MAX_DAILY_USD", 200), "maxTradesPerDay": int(env_f("MAX_TRADES_PER_DAY", 6)),
        "maxSlippageBps": env_f("MAX_SLIPPAGE_BPS", 100), "tokens": [s for s, _ in ALLOWED.values()],
    }


# ------------------------------------------------------------------ saved state (survives restarts on /data)
def load() -> dict:
    try:
        return json.loads((DATA / "trader.json").read_text())
    except (OSError, ValueError):
        return {"paused": os.environ.get("PAUSED") == "1", "day": None, "spentUsd": 0.0, "trades": 0, "log": [], "paper": None, "lastDca": 0}


def save(s: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "trader.json").write_text(json.dumps(s))


S = load()


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def roll_day(s: dict) -> None:
    if s.get("day") != today():
        s.update(day=today(), spentUsd=0.0, trades=0)


# ------------------------------------------------------------------ the guard
def guard(trade: dict, s: dict, quote_usd_out: float | None = None) -> str | None:
    """Why a trade may not go ahead, or None if it may. `trade`: {from, to, usd}."""
    lim = limits()
    roll_day(s)
    if s.get("paused"):
        return "the agent is paused (kill switch)"
    if trade["from"].lower() not in ALLOWED or trade["to"].lower() not in ALLOWED:
        return "a token that isn't on the allowed list"
    if trade["usd"] <= 0:
        return "nothing to trade"
    if trade["usd"] > lim["maxTradeUsd"] + 1e-9:
        return f"${trade['usd']:,.2f} is over the per-trade cap of ${lim['maxTradeUsd']:,.2f}"
    if s["spentUsd"] + trade["usd"] > lim["maxDailyUsd"] + 1e-9:
        return f"it would take today's total to ${s['spentUsd'] + trade['usd']:,.2f}, over the daily cap of ${lim['maxDailyUsd']:,.2f}"
    if s["trades"] >= lim["maxTradesPerDay"]:
        return f"already {s['trades']} trades today (the cap is {lim['maxTradesPerDay']})"
    if quote_usd_out is not None:
        loss_bps = (1 - quote_usd_out / trade["usd"]) * 10_000
        if loss_bps > lim["maxSlippageBps"]:
            return f"the quote loses {loss_bps:.0f} bps against the independent price (the cap is {lim['maxSlippageBps']:.0f})"
    return None


# ------------------------------------------------------------------ portfolio and strategy
def eth_price() -> float:
    p = chain.prices([WETH]).get(WETH.lower())
    if not p:
        raise RuntimeError("No WETH price from DefiLlama right now")
    return p


def balances(s: dict) -> dict:
    """{USDC, WETH} in whole tokens: the paper portfolio, a watched wallet, or the live CDP account."""
    addr = s.get("account") if live() else os.environ.get("WATCH_ADDRESS")
    if addr and chain.is_address(addr):
        got = chain.multiread([(USDC, "balanceOf(address)", ["uint256"], (addr,)), (WETH, "balanceOf(address)", ["uint256"], (addr,))])
        return {"USDC": (got[0][0] if got[0] else 0) / 1e6, "WETH": (got[1][0] if got[1] else 0) / 1e18, "source": chain.short(addr)}
    if s.get("paper") is None:
        s["paper"] = {"USDC": env_f("PAPER_USDC", 1000), "WETH": env_f("PAPER_WETH", 0)}
    return {**s["paper"], "source": "paper"}


def plan(bal: dict, price: float, s: dict) -> dict | None:
    """The trade the strategy wants now (before the guard), or None."""
    strategy = (os.environ.get("STRATEGY") or "rebalance").lower()
    if strategy == "dca":
        every = env_f("DCA_EVERY_HOURS", 24) * 3600
        if time.time() - s.get("lastDca", 0) < every:
            return None
        amount = min(env_f("DCA_USD", 25), bal["USDC"])
        return {"from": USDC, "to": WETH, "usd": round(amount, 2), "why": f"scheduled buy of ${env_f('DCA_USD', 25):,.2f} of WETH"} if amount > 0 else None
    target = env_f("TARGET_ETH_PCT", 50) / 100
    total = bal["USDC"] + bal["WETH"] * price
    if total <= 0:
        return None
    share = bal["WETH"] * price / total
    drift = env_f("DRIFT_PCT", 5) / 100
    if abs(share - target) < drift:
        return None
    usd_move = abs(share - target) * total
    if share < target:
        return {"from": USDC, "to": WETH, "usd": round(usd_move, 2), "why": f"WETH is {share * 100:.1f}% of the portfolio, under the {target * 100:.0f}% target"}
    return {"from": WETH, "to": USDC, "usd": round(usd_move, 2), "why": f"WETH is {share * 100:.1f}% of the portfolio, over the {target * 100:.0f}% target"}


def clamp(trade: dict) -> dict:
    """Shrink a wanted trade to the per-trade cap (the guard still checks everything else)."""
    cap = limits()["maxTradeUsd"]
    if trade["usd"] > cap:
        trade = {**trade, "usd": cap, "why": trade["why"] + f"; capped at ${cap:,.2f} this time"}
    return trade


# ------------------------------------------------------------------ execution
async def cdp_account():
    from cdp import CdpClient

    cdp = CdpClient()
    acct = await cdp.evm.get_or_create_account(name=os.environ.get("CDP_ACCOUNT_NAME") or "guarded-trader")
    return cdp, acct


async def cdp_swap(trade: dict, price: float) -> dict:
    """Quote with CDP, re-check the quote against the guard, then execute it."""
    from cdp.actions.evm.swap import AccountSwapOptions  # noqa: F401 - imported to fail early if the SDK changed

    cdp, acct = await cdp_account()
    try:
        dec = ALLOWED[trade["from"].lower()][1]
        amount = trade["usd"] if trade["from"] == USDC else trade["usd"] / price
        units_in = int(amount * 10**dec)
        if trade["from"] == USDC:
            await ensure_permit2(cdp, acct.address, units_in)
        q = await acct.quote_swap(from_token=trade["from"], to_token=trade["to"], from_amount=str(units_in), network="base", slippage_bps=int(limits()["maxSlippageBps"]))
        if not q.liquidity_available:
            return {"blocked": "no liquidity for that swap right now"}
        out_dec = ALLOWED[trade["to"].lower()][1]
        out_usd = int(q.min_to_amount) / 10**out_dec * (1 if trade["to"] == USDC else price)
        with _lock:
            why = guard(trade, S, out_usd)
        if why:
            return {"blocked": why}
        r = await q.execute()
        return {"tx": r.transaction_hash, "outUsd": out_usd}
    finally:
        await cdp.close()


async def ensure_permit2(cdp, owner: str, amount: int) -> None:
    """CDP swaps pull ERC-20s through Permit2: approve it once (exactly what's needed, never unlimited)."""
    have = chain.read(USDC, "allowance(address,address)", ["uint256"], owner, PERMIT2)[0]
    if have >= amount:
        return
    from cdp.evm_transaction_types import TransactionRequestEIP1559

    data = chain.calldata("approve(address,uint256)", PERMIT2, amount)
    await cdp.evm.send_transaction(address=owner, transaction=TransactionRequestEIP1559(to=USDC, data=data), network="base")


def paper_fill(s: dict, trade: dict, price: float) -> dict:
    """Dry run: fill at the independent price less 0.3% (a realistic swap cost) and update the paper portfolio."""
    if s.get("paper") is None:
        return {"simulated": True}
    cost = 0.003
    if trade["from"] == USDC:
        s["paper"]["USDC"] -= trade["usd"]
        s["paper"]["WETH"] += trade["usd"] * (1 - cost) / price
    else:
        s["paper"]["WETH"] -= trade["usd"] / price
        s["paper"]["USDC"] += trade["usd"] * (1 - cost)
    return {"simulated": True, "outUsd": trade["usd"] * (1 - cost)}


def record(s: dict, entry: dict) -> None:
    s["log"] = ([entry] + s.get("log", []))[:50]


def step() -> dict | None:
    """One pass: plan, guard, execute (or simulate), report."""
    price = eth_price()
    with _lock:
        if live() and not S.get("account"):
            S["account"] = asyncio.run(_address())
        bal = balances(S)
        want = plan(bal, price, S)
        if not want:
            save(S)
            return None
        trade = clamp(want)
        why = guard(trade, S)
    sym = lambda a: ALLOWED[a.lower()][0]  # noqa: E731
    line = f"{sym(trade['from'])} → {sym(trade['to'])} ${trade['usd']:,.2f}"
    entry = {"at": time.time(), "trade": line, "why": trade["why"], "mode": "live" if live() else "dry run"}
    if why:
        entry["blocked"] = why
        notify.send(f"Blocked a trade: {line}, because {why}. ({trade['why']})", kind="blocked")
    else:
        result = asyncio.run(cdp_swap(trade, price)) if live() else None
        with _lock:
            if result and result.get("blocked"):
                entry["blocked"] = result["blocked"]
            else:
                if not live():
                    result = paper_fill(S, trade, price)
                S["spentUsd"] += trade["usd"]
                S["trades"] += 1
                if (os.environ.get("STRATEGY") or "").lower() == "dca":
                    S["lastDca"] = time.time()
                entry.update(result or {})
        if entry.get("blocked"):
            notify.send(f"Blocked a trade: {line}, because {entry['blocked']}.", kind="blocked")
        elif live():
            notify.send(f"Traded {line} on Base ({trade['why']}). https://basescan.org/tx/{entry.get('tx')}", kind="trade")
        else:
            notify.send(f"Dry run: would trade {line} ({trade['why']}). Nothing was sent.", kind="dry-run")
    with _lock:
        record(S, entry)
        save(S)
    return entry


async def _address() -> str:
    cdp, acct = await cdp_account()
    await cdp.close()
    return acct.address


# ------------------------------------------------------------------ the agent
agent = Agent("Guarded Trader", "A trading agent on Base with hard limits on every trade, a daily cap and a kill switch.", "Built for Base · Coinbase CDP")


def admin(headers) -> bool:
    key = os.environ.get("ADMIN_KEY")
    return bool(key) and headers.get("authorization") == f"Bearer {key}"


def set_paused(paused: bool, body, headers):
    if not admin(headers):
        return 401, {"error": "Send Authorization: Bearer <ADMIN_KEY>"}
    with _lock:
        S["paused"] = paused
        save(S)
    notify.send(f"Trading {'paused' if paused else 'resumed'} from the API.", kind="kill-switch")
    return 200, {"paused": paused}


async def self_test(network: str) -> dict:
    """Live keys check with nothing at risk: send 0 ETH from the CDP account to itself (Base Sepolia by default)."""
    from cdp.evm_transaction_types import TransactionRequestEIP1559

    cdp, acct = await cdp_account()
    try:
        tx = await cdp.evm.send_transaction(address=acct.address, transaction=TransactionRequestEIP1559(to=acct.address, value=0), network=network)
        return {"account": acct.address, "network": network, "tx": tx}
    finally:
        await cdp.close()


def api_self_test(body, headers):
    if not admin(headers):
        return 401, {"error": "Send Authorization: Bearer <ADMIN_KEY>"}
    if not all(os.environ.get(k) for k in ("CDP_API_KEY_ID", "CDP_API_KEY_SECRET", "CDP_WALLET_SECRET")):
        return 400, {"error": "Set CDP_API_KEY_ID, CDP_API_KEY_SECRET and CDP_WALLET_SECRET first"}
    network = body.get("network") or "base-sepolia"
    if network not in ("base-sepolia", "base"):
        return 400, {"error": "network must be base-sepolia or base"}
    out = asyncio.run(self_test(network))
    notify.send(f"Self-test on {network}: the CDP wallet {chain.short(out['account'])} signed and sent a 0 ETH transaction to itself ({out['tx']}).", kind="self-test")
    return 200, out


agent.post("/api/self-test", api_self_test)
agent.post("/api/pause", lambda body, headers: set_paused(True, body, headers))
agent.post("/api/resume", lambda body, headers: set_paused(False, body, headers))


def status() -> dict:
    with _lock:
        roll_day(S)
        return {"mode": "live" if live() else "dry run", "paused": S.get("paused", False), "limits": limits(), "today": {"spentUsd": S["spentUsd"], "trades": S["trades"]}, "decisions": S.get("log", [])[:20]}


agent.get("/api/decisions", lambda p, q: (200, status()), paid="/api/decisions : the agent's limits, today's usage and its last 20 decisions (trades and blocks)")
agent.tool("trader_status", "The guarded trader's mode, limits, today's usage and recent decisions, including blocked trades and why.", {}, [], status)
agent.tool("check_trade", "Would the guard allow this trade right now? from/to: USDC or WETH; usd: size in dollars.",
           {"from_token": {"type": "string", "enum": ["USDC", "WETH"]}, "to_token": {"type": "string", "enum": ["USDC", "WETH"]}, "usd": {"type": "number"}}, ["from_token", "to_token", "usd"],
           lambda from_token, to_token, usd: (lambda why: {"allowed": why is None, "reason": why})(guard({"from": USDC if from_token == "USDC" else WETH, "to": USDC if to_token == "USDC" else WETH, "usd": float(usd)}, dict(S))))


def page() -> str:
    st = status()
    lim = st["limits"]
    try:
        price = eth_price()
        with _lock:
            bal = balances(S)
        total = bal["USDC"] + bal["WETH"] * price
        port = table(["Holding", "Amount", "Value"], [["USDC", f"{bal['USDC']:,.2f}", usd(bal["USDC"])], ["WETH", f"{bal['WETH']:,.5f}", usd(bal["WETH"] * price)], ["<b>Total</b>", html.escape(bal["source"]), f"<b>{usd(total)}</b>"]], {1, 2})
    except Exception as e:  # noqa: BLE001
        port = f"<p class=err>Couldn't read the portfolio: {html.escape(str(e))}</p>"
    mode = ("<span class=pill style='color:var(--bad)'>LIVE: trades for real</span>" if st["mode"] == "live" else "<span class=pill>DRY RUN: real prices, nothing sent</span>")
    kill = "<span class=bad>Paused (kill switch on)</span>" if st["paused"] else "<span class=ok>Running</span>"
    rows = []
    for d in st["decisions"]:
        outcome = f"<span class=bad>Blocked</span><div class=sub>{html.escape(d['blocked'])}</div>" if d.get("blocked") else (f"<a href='https://basescan.org/tx/{html.escape(d['tx'])}'>Traded</a>" if d.get("tx") else "<span class=ok>Simulated</span>")
        rows.append([ago(d["at"]), html.escape(d["trade"]), html.escape(d["why"]), outcome])
    guards = table(["Guard", "Limit", "Today"], [
        ["Per trade", usd(lim["maxTradeUsd"]), "—"], ["Per day", usd(lim["maxDailyUsd"]), usd(st["today"]["spentUsd"])],
        ["Trades per day", str(lim["maxTradesPerDay"]), str(st["today"]["trades"])], ["Price check", f"{lim['maxSlippageBps']:.0f} bps vs DefiLlama", "—"],
        ["Tokens", ", ".join(lim["tokens"]), "—"], ["Kill switch", kill, "—"]], {1, 2})
    strategy = (os.environ.get("STRATEGY") or "rebalance").lower()
    desc = f"Keeps {env_f('TARGET_ETH_PCT', 50):.0f}% in WETH, trading when it drifts {env_f('DRIFT_PCT', 5):.0f} points." if strategy != "dca" else f"Buys ${env_f('DCA_USD', 25):,.2f} of WETH every {env_f('DCA_EVERY_HOURS', 24):.0f} hours."
    return agent.shell(
        f"<p>{mode} {html.escape(desc)}</p><div class=cols><section><h2>Portfolio</h2>{port}</section><section><h2>Guards</h2>{guards}</section></div>"
        f"<section><h2>Decisions</h2>{table(['When', 'Trade', 'Why', 'Outcome'], rows) if rows else '<p class=empty>No trades wanted yet: the strategy trades when it needs to.</p>'}</section>"
        f"<section><h2>Live</h2>{agent.feed_html()}</section>"
    )


if __name__ == "__main__":
    agent.every(env_f("CHECK_EVERY_MINUTES", 10), step)
    agent.serve(page)
