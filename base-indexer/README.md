# Token indexer + Postgres

Indexes every transfer of an ERC-20 on Base into Postgres: top holders, recent transfers and any wallet's history, as a page and a JSON API.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=base-token-indexer)

Step by step with screenshots: [the base-indexer guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/base-token-indexer).

## Variables

| Variable | What it's for |
| --- | --- |
| `DATABASE_URL` | Set by CLI |
| `TOKEN_ADDRESS` | The ERC-20 to index |
| `START_BLOCK` | The token's deploy block, for full balances |
| `CONFIRMATIONS` | Blocks to wait (default 3) |
| `RPC_URL` | Your Base RPC (strongly recommended) |

## Routes

- `GET /` holders and transfers
- `GET /api/stats`
- `GET /api/holders`
- `GET /api/transfers?address=`

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

Without START_BLOCK it starts 50,000 blocks back, so balances count only transfers since then. Busy tokens need your own RPC.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
