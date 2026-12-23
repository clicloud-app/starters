# Webhook inbox + Postgres

See exactly what Stripe, GitHub, Shopify or any service sends to a webhook, before you write the code for it.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=starter-webhook-inbox)

Step by step with screenshots: [the webhook-inbox guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/webhook-inbox).

## Variables

| Variable | What it's for |
| --- | --- |
| `DATABASE_URL` | Set by CLI |
| `INBOX_TOKEN` | The secret part of the webhook address (CLI makes one) |
| `ADMIN_KEY` | The password for `/inbox` (CLI makes one) |

## Routes

- `ANY /hook/<INBOX_TOKEN>/…` records the request
- `GET /inbox` the newest 100

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

Authorization, cookie and API-key headers are never stored. It keeps the newest 500 requests.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
