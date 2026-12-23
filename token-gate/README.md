# Token-gated page

Holders of your token or NFT on Base sign in with their wallet and see members-only content. Works with smart wallets.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=base-token-gate)

Step by step with screenshots: [the token-gate guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/base-token-gate).

## Variables

| Variable | What it's for |
| --- | --- |
| `TOKEN_ADDRESS` | Your ERC-20 or ERC-721 on Base |
| `MIN_BALANCE` | How many they need (default 1) |
| `MEMBERS_TEXT` | What holders see |
| `MEMBERS_LINK` | A button for holders, like a Discord invite (optional) |
| `SESSION_SECRET` | Set by CLI |
| `RPC_URL` | Your Base RPC (recommended) |

## Routes

- `GET /` sign in or members' content

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

Sign-in is a free signature, never a transaction. The app reads balances only; it holds no keys.

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
