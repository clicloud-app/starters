# NFT mint page

A mint page for your NFT collection on Base. Collectors mint from their own wallet; the app holds no keys.

[![Deploy to CLI](https://api.clicloud.app/v1/deploy-button.svg)](https://app.clicloud.app/deploy?template=base-mint-page)

Step by step with screenshots: [the mint-page guide](https://github.com/clicloud-app/guides-and-demos/tree/main/demos/base-mint-page).

## Variables

| Variable | What it's for |
| --- | --- |
| `CONTRACT_ADDRESS` | Your NFT contract |
| `MINT_FUNCTION` | `mint(uint256)` (default), `mint()` or `mint(address,uint256)` |
| `PRICE_ETH` | Per item; `0` for free |
| `MAX_PER_TX` | Default 5 |
| `COLLECTION_NAME` / `DESCRIPTION` / `IMAGE_URL` | What the page shows |
| `RPC_URL` | Your Base RPC (recommended) |

## Routes

- `GET /` the mint page

Every app answers `GET /health`, which is how CLI knows it's up.

## Notes

It shows minted / total when the contract has `totalSupply` and `maxSupply` (or set MAX_SUPPLY).

## Run it locally

```sh
npm install
npm test
PORT=3000 npm start
```
