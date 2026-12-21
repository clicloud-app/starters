# Treasury Watch

Keeps an eye on a team's Safes (or any wallets) on Base.

Balances in dollars and the runway they buy, every large transfer in or out, and any change to a
Safe's signers or threshold, the moment it happens. Read-only: it never holds a key.

## Settings

Set these in the service's Variables on CLI.

```
SAFES               Safe (or wallet) addresses, comma-separated
TOKENS              extra token addresses to count (USDC, WETH, cbBTC, AERO, EURC, USDbC, DAI… are counted already)
MONTHLY_BURN_USD    what the team spends a month, for the runway (optional)
LARGE_TRANSFER_USD  alert on transfers at least this big (default 10,000)
SUMMARY_HOUR_UTC    send a daily summary at this hour (optional, 0–23)
CHECK_EVERY_MINUTES default 5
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
