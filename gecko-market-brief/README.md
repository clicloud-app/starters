# Gecko Market Brief + Postgres

A short daily market brief, written by an AI model from live CoinGecko data and posted to Telegram or Discord, with a public archive page. Without an AI model it posts a plain data brief.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-gecko-market-brief)

Step by step with screenshots: [the gecko-market-brief guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/gecko-market-brief).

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
| `DATABASE_URL` | Set by CLI |
| `ADMIN_KEY` | For `POST /brief` (write one now) |
| `COINS` | Default bitcoin,ethereum,solana |
| `NETWORK` | Trending pools from (default base) |
| `BRIEF_HOUR_UTC` | Default 13 |
| `AUDIENCE` | Who it's for |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | Optional |
| `DISCORD_WEBHOOK_URL` | Optional |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `AI_MODEL` | CLI's AI models, or any OpenAI-compatible API (Claude works too) |
| `COINGECKO_API_KEY` | Optional |

## Routes

- `GET /` the latest brief and the archive
- `POST /brief?key=ADMIN_KEY` write one now

Every app answers `GET /health`, which is how CLI knows it's up.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
