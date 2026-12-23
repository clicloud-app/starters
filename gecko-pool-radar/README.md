# Gecko Pool Radar + Postgres

Watches new liquidity pools on Base (or any network) through CoinGecko's GeckoTerminal data, keeps the ones that pass your filters, takes a closer look at each token, and posts them to Telegram or Discord with a live chart page. Not financial advice: new pools are often scams; it finds activity, it doesn't vouch for it.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-gecko-pool-radar)

Step by step with screenshots: [the gecko-pool-radar guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/gecko-pool-radar).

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
| `NETWORK` | Default base |
| `MIN_LIQUIDITY_USD` | Default 20000 |
| `MIN_VOLUME_1H_USD` | Default 5000 |
| `MIN_BUYERS_1H` | Default 10 |
| `MAX_AGE_MINUTES` | Default 120 |
| `EVERY_MINUTES` | Default 2 |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | Optional |
| `DISCORD_WEBHOOK_URL` | Optional |
| `COINGECKO_API_KEY` | Optional |

## Routes

- `GET /` the radar
- `GET /api/pools` the same as JSON

Every app answers `GET /health`, which is how CLI knows it's up.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
