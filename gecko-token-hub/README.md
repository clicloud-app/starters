# Gecko Token Hub

A home page for a token, live from CoinGecko: price, market cap, liquidity, volume, pools and a live chart, with your project's description, links and a buy button, on your own domain.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-gecko-token-hub)

Step by step with screenshots: [the gecko-token-hub guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/gecko-token-hub).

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
| `TOKEN_ADDRESS` | Your token's contract |
| `NETWORK` | Default base |
| `ABOUT` | A paragraph about the project |
| `LINKS` | `Label|https://url` pairs separated by `;` |
| `BUY_URL` | Where to buy (optional) |
| `ACCENT` | A CSS colour (optional) |
| `COINGECKO_API_KEY` | Optional |

## Routes

- `GET /` the token page
- `GET /api/token` the same as JSON

Every app answers `GET /health`, which is how CLI knows it's up.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
