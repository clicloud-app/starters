# Aerodrome Scout

An agent that watches Aerodrome on Base around the clock, sells what it knows to other agents, and shows how much of its own hosting that pays for.

- **Scouts the pools:** the best pools by APR, TVL, volume or emissions (ignoring pools with little liquidity), and posts when a pool appears, emissions switch on or off, or an APR doubles.
- **Watches positions** (optional): out of range / back in range, new and closed positions, emissions to claim, and a daily summary.
- **Sells its data** through CLI: a paid API (`/api/opportunities`, `/api/allocation`, `/api/pools/<address>`, `/api/wallets/<address>`) and four MCP tools (`aerodrome_top_pools`, `aero_allocation`, `aerodrome_pool`, `aerodrome_wallet_positions`). Callers pay per call over x402; the money lands as the project's credit.
- **Shows where allocating earns most on Aero:** since the Oct 2026 merger, Aero streams AERO to pools by sAERO allocation (Predictive Allocation) instead of weekly votes. Operators earn the fees of the AERO-earning liquidity they allocate to, so the page ranks pools whose share of those fees is above their share of rewards, and shows Aero's allocation error. `/api/allocation` and the `aero_allocation` MCP tool sell the same.
- **Shows its scoreboard:** the page leads with what it earned from paid calls against what its hosting cost, its runway, and a live feed of alerts and paid calls.

It's **read-only**. It reads Aerodrome through Aerodrome's [Sugar SDK](https://github.com/velodrome-finance/sugar-sdk) and never holds a key.

## Telegram

Paste a bot token from @BotFather, open the scout's page and press **Connect Telegram**, then Start. That chat gets the alerts, starting with a list of what it found. The link works once; after that, commands only answer that chat:

- `/status`: positions right now (value, range, price, what's unclaimed)
- `/pools`: the best pools right now
- `/watch 0x…` and `/unwatch 0x…`: change the watched wallets, no redeploy
- `/test`: send a test alert
- `/disconnect`: stop alerts in this chat

Alerts: close to the edge of a range, out of range (with what it earned so far), back in range (with how long it was out), new and closed positions, and a daily summary.

## Show it off

- **Range bars:** each position shows its band, the zones near its edges, today's price as a marker, and the last day's price under it. Out of range, it suggests a new range of the same width around today's price, with a link to fix it on Aerodrome (you sign; the scout never holds a key).
- **Live page:** the scoreboard and the feed update every few seconds; paid calls flash in as they arrive.
- **Share card:** `/card` is a page with a preview image (`/card.png`) for posting the scout on X or Telegram.
- **A buyer agent:** `buyer_agent.py` is a second agent that pays for the scout's data over x402, so you can watch one agent pay another. See DEMO.md for a full demo run.

## Sell its data

In the service on CLI:

1. **Paid API:** the template turns on paid routes for `/api/opportunities`, `/api/allocation`, `/api/pools/*` and `/api/wallets/*` at $0.01 a call. Change prices in the service's Paid API, or ask your agent: `PUT /v1/services/<id>/paywall`. An unpaid call gets a 402 with the price.
2. **MCP tools:** turn on MCP at path `/mcp` with a price per tool (for example $0.02). Agents connect to the gateway URL CLI gives you, not the app; the app refuses calls that don't come through it.
3. **Scoreboard:** set `CLI_API_KEY` to a CLI API key with only the **read** scope. The template already fills in `CLI_PROJECT_ID` and `CLI_SERVICE_ID`.

## Settings

| Variable | |
|---|---|
| `WALLETS` | Base addresses whose positions to watch, comma-separated. Optional. |
| `SCOUT` | `off` to only watch positions. On by default. |
| `SUGAR_RPC_URI_8453` | A Base RPC URL. Recommended: the public one is rate-limited, and a pool scan makes many calls. |
| `TELEGRAM_BOT_TOKEN` | Telegram alerts. Make a bot with @BotFather (`/newbot`), paste its token here, then open the scout's page and press **Connect Telegram**: no chat id needed. |
| `TELEGRAM_CHAT_ID` | Only to post in a channel or group: its `@handle` or id. The bot must be an admin there. |
| `EDGE_ALERT_PCT` | Warn when the price gets this close (in %) to the edge of a position's range. Default 0.3. |
| `WATCH_KEY` | Lets the page add and remove wallets (`/?key=…`). Without it, use `/watch` in Telegram. `PAGE_KEY` works too. |
| `HOT_APR` | Pools above this APR (%) are tagged "volatile" and listed after the steady ones. Default 1000. |
| `STATIC_CACHE_HOURS` | How long pool pairs, gauges and token names are kept before being read again. Default 6. |
| `DISCORD_WEBHOOK_URL` | Discord alerts. |
| `CHECK_EVERY_MINUTES` | How often to look at positions. Default 10. |
| `SCAN_EVERY_MINUTES` | How often to scan every pool. Default 15. |
| `RPC_TIMEOUT_SECONDS` | How long one RPC request may take. Default 180: Sugar reads every pool in a few large calls, which can take more than a minute on most providers. |
| `SUGAR_CONCURRENCY` | How many Sugar requests run at once. Default 2: Aerodrome has tens of thousands of pools, and asking for every page at once times out on small instances. |
| `POOLS_CACHE_MINUTES` | How long the position check reuses the last pool scan instead of reading every pool again. Default 20. |
| `SLIPSTREAM_NFPMS` | Position managers to read concentrated positions from directly, comma-separated. Default: Aerodrome's Slipstream V3 (`0x4857DB576eE0e45F10525eC59527BfD10beeC60b`), which this Sugar release doesn't cover. |
| `PRICE_EXTRA_TOKENS` | Extra token addresses to price, comma-separated. USDC, AERO, WETH and the main routing tokens are always priced. |
| `SLIPSTREAM_FACTORIES` | Slipstream V3 factories whose pools the scan reads directly, comma-separated. Default: `0x9cb220581b91b0c83223012fe69688b92ad07a76`. |
| `GROWTH_WINDOW_BLOCKS` | How far back (in blocks) the scan measures emissions and fees for V3 pools. Default 1800, about an hour. |
| `GROWTH_LONG_WINDOW_BLOCKS` | For pools nobody touched in that window, look this far back instead. Default 43,200, about a day. |
| `POOL_NEWS_MAX` | More pool changes than this in one scan go out as a single message. Default 3. |
| `SUGAR_POOLS` | Also read the older pools through Sugar. Default on; `off` makes scans faster. |
| `MIN_TVL` | Ignore pools with less liquidity than this, in dollars. Default 50000. |
| `SUMMARY_HOUR_UTC` | Hour for the daily positions summary, 0–23. Default 13. `off` for none. |
| `EMISSIONS_ALERT_USD` | Alert when a position's unclaimed emissions pass this many dollars. |
| `CLI_API_KEY` | Read-only CLI API key for the scoreboard. |
| `CLI_PROJECT_ID`, `CLI_SERVICE_ID` | This app's project and service on CLI (`${{watcher.PROJECT_ID}}`, `${{watcher.ID}}`). |
| `PAGE_KEY` | If set, the page and `/api/positions` need `?key=<PAGE_KEY>`. The paid API and MCP don't. |

## Run it yourself

```
pip install -r requirements.txt
python app.py
```

Tests (no network): `python -m unittest test_watcher.py test_scout.py`

## Change it

- `scout.py` ranks pools and decides what pool news is worth posting.
- `watcher.py` does the same for positions.
- `mcp.py` is the MCP server: tools and their descriptions.
- `cli_api.py` reads the scoreboard from CLI.
- `chain.py` reads Aerodrome through Sugar; `notify.py` sends messages; `app.py` runs it all and serves the page.
