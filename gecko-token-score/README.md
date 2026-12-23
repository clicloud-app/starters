# Gecko Token Score API

A paid API: a health score from 0 to 100 for any token CoinGecko tracks onchain, with the reasons (liquidity depth, trading, pools, recent activity, steadiness). Buyers pay per call over x402 through CLI's paywall; the app pays CoinGecko per call the same way. A quick read of liquidity and trading, not financial advice or an audit.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-gecko-token-score)

Step by step with screenshots: [the gecko-token-score guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/gecko-token-score).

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
| `EXAMPLES` | `network:address` pairs scored on the free page (default CLI, AERO and VIRTUAL on Base) |
| `COINGECKO_API_KEY` | Optional |

## Routes

- `GET /` free: what it sells, with example scores
- `GET /api/score/:network/:address` paid per call over x402 ($0.02 by default; change it in the Paid API tab)

Every app answers `GET /health`, which is how CLI knows it's up.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
