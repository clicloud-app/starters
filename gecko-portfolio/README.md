# Gecko Portfolio

What your Base wallets hold and what it's worth, priced by CoinGecko, with an alert when the total moves. Balances are read straight from Base: no keys, read-only.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-gecko-portfolio)

Step by step with screenshots: [the gecko-portfolio guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/gecko-portfolio).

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
| `WALLETS` | `label:0xaddress` pairs, comma-separated |
| `TOKENS` | Extra Base tokens to count, on top of ETH, USDC, WETH, cbBTC, cbETH, AERO, VIRTUAL and DEGEN |
| `ALERT_PCT` | Alert when the total moves this much in 24h (default 5) |
| `EVERY_MINUTES` | Default 10 |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | Optional |
| `DISCORD_WEBHOOK_URL` | Optional |
| `RPC_URL` | Your Base RPC (recommended) |
| `COINGECKO_API_KEY` | Optional |

## Routes

- `GET /` the portfolio
- `GET /api/state` the same as JSON

Every app answers `GET /health`, which is how CLI knows it's up.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
