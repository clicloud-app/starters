# Paid API (x402)

Sell an API per call in USDC on Base. CLI's paywall takes the payment before a request reaches the app, so there's no payment code to write.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=base-x402-api)

Step by step with screenshots: [the x402-api guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/base-x402-api).

## Variables

| Variable | What it's for |
| --- | --- |
| `API_NAME` | Shown on its page |
| `RPC_URL` | Your Base RPC (recommended) |
| `NETWORK` | `base` or `base-sepolia` |

## Routes

- `GET /api/eth-price` (paid)
- `GET /api/gas` (paid)
- `GET /api/wallet/:address` (paid)
- `GET /` free list of routes

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

Replace the three example routes with yours and set each route's price in the app's Paid API tab. AI agents can pay with x402 too.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
