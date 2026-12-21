# Farcaster Publisher

Puts your agents where Base's users are, on Farcaster (and Telegram).

Three ways in:
  - Other agents POST /publish with a secret: {"text": "…", "embeds": ["https://…"], "channel": "base"}
  - It relays new alerts from your other agents' live feeds (any CLI starter's /api/live, the Aerodrome
    Scout's included): set RELAY_FROM to their URLs.
  - A daily Base digest: ETH, AERO and cbBTC prices and moves, and gas, at DIGEST_HOUR_UTC.

Casts go out through Neynar. Without NEYNAR_API_KEY and NEYNAR_SIGNER_UUID it runs as a dry run: the page
shows exactly what it would have cast.

## Settings

Set these in the service's Variables on CLI.

```
NEYNAR_API_KEY, NEYNAR_SIGNER_UUID   an approved signer made with that key
FARCASTER_CHANNEL   the default channel (for example "base"); optional
PUBLISH_SECRET      secret other agents send as Authorization: Bearer <PUBLISH_SECRET>
RELAY_FROM          other agents' URLs, comma-separated (it reads <url>/api/live)
RELAY_KINDS         which alert kinds to relay (default: all; for example "danger,warn,transfer")
DIGEST_HOUR_UTC     post the daily digest at this hour (optional)
MAX_CASTS_PER_HOUR  default 10
ALSO_TELEGRAM=1     send everything to Telegram too (TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID)
```

## Alerts

Telegram (`TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`), Discord (`DISCORD_WEBHOOK_URL`) and Farcaster through Neynar (`NEYNAR_API_KEY` + `NEYNAR_SIGNER_UUID`, optional `FARCASTER_CHANNEL`). Without the Neynar values, Farcaster runs as a dry run and the page shows what it would have cast.

## Run it locally

```
pip install -r requirements.txt
python app.py   # http://localhost:8000
python -m unittest
```

`kit_*.py` are shared with the other Base starters: edit them in `_kit/` and run `python _kit/sync.py`.
