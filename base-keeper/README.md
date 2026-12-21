# Base Keeper

Runs a protocol's upkeep and scheduled calls on Base, simulating every one first.

Two kinds of job:
  - Upkeeps: contracts with the Chainlink-compatible checkUpkeep(bytes) / performUpkeep(bytes). Each run
    asks checkUpkeep; when it says yes, the keeper simulates performUpkeep and sends it.
  - Scheduled calls: any function on any contract, every N minutes (harvest, distribute, accrue…).

Every transaction is simulated against the live chain before it's sent, and only ever goes to the
contracts you list. It starts in dry run: it checks and simulates everything and reports what it
would send. It only sends with LIVE=1 and a funded keeper key.

## Settings

Set these in the service's Variables on CLI.

```
UPKEEPS            upkeep contracts, comma-separated (CHECK_DATA: optional hex passed to checkUpkeep)
CALLS              scheduled calls, JSON: [{"label": "…", "to": "0x…", "signature": "harvest()", "args": [], "everyMinutes": 60}]
LIVE=1 + KEEPER_PRIVATE_KEY   send for real (a dedicated key holding only gas money)
MAX_GAS_GWEI       never pay more than this per gas (default 1)
MAX_TX_PER_HOUR    default 12
LOW_BALANCE_ETH    alert when the keeper's ETH falls below this (default 0.002)
NETWORK            base (default) or base-sepolia
CHECK_EVERY_MINUTES  default 2
```

## Going live

1. Make a fresh key that holds only gas money and set it as `KEEPER_PRIVATE_KEY` (a secret). Keep `LIVE` unset and watch a few dry runs: every job should say "Simulated OK".
2. To try it on testnet first: `NETWORK=base-sepolia`, fund the key from a Base Sepolia faucet, point `UPKEEPS`/`CALLS` at your testnet contracts, then `LIVE=1`.
3. On mainnet, set `MAX_GAS_GWEI` and `MAX_TX_PER_HOUR` to what you're willing to spend, then `LIVE=1`. It only ever sends to the contracts you list, and only after the simulation passes.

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
