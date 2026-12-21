# Lending Sentinel

Watches borrow positions on Morpho and Moonwell (Base) and warns before liquidation.

For each watched wallet it reads every Morpho Blue market it borrows in and its Moonwell account,
straight from the contracts: collateral, debt, the health factor, how far the collateral price can fall
before liquidation, and the market's borrow rate. It alerts when a position gets close to liquidation
and when borrow rates jump, with a link to repay or add collateral. Read-only: it never holds a key.

## Settings

Set these in the service's Variables on CLI.

```
WALLETS            Base addresses to watch, comma-separated
WARN_HF            alert below this health factor (default 1.25)
DANGER_HF          urgent alert below this (default 1.1)
RATE_JUMP_PTS      alert when a borrow rate moves this many points (default 3)
CHECK_EVERY_MINUTES  default 5
RPC_URL            optional, recommended: your Base RPC
Alerts: TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID, DISCORD_WEBHOOK_URL, NEYNAR_API_KEY + NEYNAR_SIGNER_UUID
```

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
