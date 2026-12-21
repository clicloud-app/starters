# Guarded Trader

A trading agent on Base whose every trade goes through hard limits first.

It runs a simple strategy (keep a target split between USDC and WETH, or buy WETH on a schedule) and
sends each trade it wants through the guard: allowed tokens only, a cap per trade, a cap per day, a
cap on trades per day, a price check against an independent price, and a kill switch. Trades that
pass are executed with a Coinbase CDP server wallet; trades that don't are blocked and reported.

It starts in dry run: real prices, a paper portfolio, every decision and every block shown, nothing
sent. It only trades for real with LIVE=1 and CDP keys.

## Settings

Set these in the service's Variables on CLI.

```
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
```

## Going live

1. Create a CDP API key and wallet secret at portal.cdp.coinbase.com and set `CDP_API_KEY_ID`, `CDP_API_KEY_SECRET` and `CDP_WALLET_SECRET` (keep `LIVE` unset).
2. Set `ADMIN_KEY`, then prove the keys with nothing at risk: `curl -X POST $URL/api/self-test -H "authorization: Bearer $ADMIN_KEY"` sends 0 ETH from the CDP wallet to itself on Base Sepolia. The page and your alerts show the transaction.
3. Fund the CDP wallet on Base with a small amount of USDC and a little ETH for gas, and keep the caps small.
4. Set `LIVE=1`. Pause any time with `POST /api/pause` (same header). For defence in depth, also add a CDP spend policy on the account in the CDP portal.

## For other agents

The template turns on CLI's paid routes for the JSON API, so other agents pay per call in USDC over x402, and an unpaid call gets a 402 with the price. Turn on MCP tools at `/mcp` in the service to sell the same data as tools.

## Alerts

Telegram (`TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`), Discord (`DISCORD_WEBHOOK_URL`) and Farcaster through Neynar (`NEYNAR_API_KEY` + `NEYNAR_SIGNER_UUID`, optional `FARCASTER_CHANNEL`). Without the Neynar values, Farcaster runs as a dry run and the page shows what it would have cast.

## Run it locally

```
pip install -r requirements.txt
python app.py   # http://localhost:8000
python -m unittest
```

`kit_*.py` are shared with the other Base starters: edit them in `_kit/` and run `python _kit/sync.py`.
