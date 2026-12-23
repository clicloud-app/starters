# Gecko Agent Kit

A market agent that runs around the clock and pays for its own CoinGecko data. It watches your coins and Base tokens and the trending pools, keeps a live board, alerts you on big moves, and shows every data call and what it cost.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-gecko-agent)

Step by step with screenshots: [the gecko-agent guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/gecko-agent).

## Where the data comes from

Every request goes the best way available:

1. **x402, paid from your CLI project's balance.** Turn on **Paying for APIs** for the app in CLI (its Payments tab, with a cap per call and per day) and redeploy. CoinGecko's pay-per-use endpoints are then paid per request in USDC, with no API key and no wallet in the app. The app's page shows every call and what it cost.
2. **Your CoinGecko API key**, if you set `COINGECKO_API_KEY` (and `COINGECKO_PLAN=pro` for a paid plan).
3. **CoinGecko's free public APIs** otherwise: rate-limited, fine for trying it.

CoinGecko sells five endpoints over x402 today (simple price, token price, token data, trending pools, search pools); anything else uses 2 or 3.

Data and attribution: [CoinGecko](https://www.coingecko.com). This starter isn't made by or affiliated with CoinGecko.

## Variables

| Variable | What it's for |
| --- | --- |
| `COINS` | CoinGecko coin ids (default bitcoin,ethereum,solana) |
| `TOKENS` | Base token addresses to watch |
| `NETWORK` | Network for trending pools (default base) |
| `EVERY_MINUTES` | How often it checks (default 5) |
| `MOVE_ALERT_PCT` | Alert on 24h moves this big (default 5) |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | Alerts to Telegram (optional) |
| `DISCORD_WEBHOOK_URL` | Alerts to Discord (optional) |
| `COINGECKO_API_KEY` | Optional |

## Routes

- `GET /` the board
- `GET /api/state` the same as JSON

Every app answers `GET /health`, which is how CLI knows it's up.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
