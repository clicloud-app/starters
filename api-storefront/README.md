# API Storefront

Sell any API, or this one's live Base data, per call in USDC over x402.

CLI does the charging: the template turns on paid routes for /api/* (and MCP tools at /mcp), so an
unpaid call gets a 402 with the price and a paid one reaches this app. The app forwards it to your
API, adds your API's secret on the way, and shows what it has earned against what it costs to host.

## Settings

Set these in the service's Variables on CLI.

```
UPSTREAM_URL      your API's base URL (https://api.example.com). Empty: serve the built-in Base data.
UPSTREAM_HEADER   optional, secret: a header added to every forwarded call ("Authorization: Bearer …")
ENDPOINTS         optional: what you sell, one per line or ";"-separated as path|description
STORE_NAME        the page's title (default "API Storefront")
RPC_URL           optional: your Base RPC, for the built-in data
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
