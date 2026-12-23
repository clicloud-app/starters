# USDC checkout

Payment links in USDC on Base: make a link, share it, and see it marked paid when the money arrives. Signed webhooks for your shop.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=base-usdc-checkout)

Step by step with screenshots: [the usdc-checkout guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/base-usdc-checkout).

## Variables

| Variable | What it's for |
| --- | --- |
| `DATABASE_URL` | Set by CLI |
| `RECEIVE_ADDRESS` | Your wallet |
| `ADMIN_KEY` / `API_KEY` | Set by CLI |
| `WEBHOOK_URL` / `WEBHOOK_SECRET` | Called when a link is paid (optional) |
| `SHOP_NAME` | Shown on the pay page |
| `EXPIRES_MINUTES` | Default 60 |
| `RPC_URL` | Your Base RPC (recommended) |

## Routes

- `GET /admin` make links
- `POST /api/invoices`
- `GET /api/invoices/:id`
- `GET /pay/:id` the page you share

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

Each link asks for a unique amount (your price plus under one cent), which is how a payment is matched. The payer must send that exact amount. The app only watches Base; it can't move funds.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
