# Aerodrome position watcher

Watches your Aerodrome positions on Base around the clock and tells you when something changes:

- **Out of range / back in range** for concentrated-liquidity (Slipstream) positions.
- **New positions and closed ones.**
- **Emissions to claim**, once a position's unclaimed emissions pass an amount you choose.
- **A daily summary** of every position: value, range, APR, unclaimed fees and emissions.

Alerts go to Telegram and/or Discord. The service URL shows a live status page (`/`) and the same data as JSON (`/api/positions`).

It's **read-only**. It reads positions through Aerodrome's [Sugar SDK](https://github.com/velodrome-finance/sugar-sdk) and never holds a key, so it can't move anything.

## Settings

| Variable | |
|---|---|
| `WALLETS` | Base addresses to watch, separated by commas. Required. |
| `SUGAR_RPC_URI_8453` | A Base RPC URL. Recommended: the public one is rate-limited. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Telegram alerts. Make a bot with @BotFather, message it once, then get the chat id from `https://api.telegram.org/bot<token>/getUpdates`. |
| `DISCORD_WEBHOOK_URL` | Discord alerts. Channel settings → Integrations → Webhooks. |
| `CHECK_EVERY_MINUTES` | How often to look. Default 10. |
| `SUMMARY_HOUR_UTC` | Hour for the daily summary, 0–23. Default 13. `off` for none. |
| `EMISSIONS_ALERT_USD` | Alert when a position's unclaimed emissions pass this many dollars. |
| `PAGE_KEY` | If set, the status page needs `?key=<PAGE_KEY>`. Positions are public on-chain anyway, but this keeps the page to you. |

## Run it yourself

```
pip install -r requirements.txt
WALLETS=0xYourAddress python app.py
```

Tests (no network): `python -m unittest test_watcher.py`

## Change it

- `watcher.py` decides what counts as news and how messages read. Start here.
- `chain.py` reads positions through Sugar.
- `notify.py` sends messages.
- `app.py` runs the loop and the status page.
