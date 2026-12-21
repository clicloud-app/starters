# Demo: an agent that runs a business by itself

About 90 seconds, recorded in one take. The story: one sentence deploys an agent that watches real
money on Aerodrome, sells what it knows to other agents, and pays its own hosting.

## Before you record

1. **Fresh account, funded.** Sign in to CLI with a new wallet and add $10 of credit, so the deploy
   in shot 1 is real and doesn't stop to ask for credit.
2. **Bot ready.** Make a Telegram bot with @BotFather and keep its token in your clipboard. Have
   Telegram open on your phone next to the screen.
3. **Position ready.** A small Slipstream position on the wallet you'll watch, with a narrow range
   (about ±0.5%) so it gets close to an edge during the recording. Check the scout's page shows it.
4. **Buyer ready.** A fresh wallet with $2 of USDC on Base for `buyer_agent.py`. Never one that holds
   anything else.
5. **Seed the scoreboard.** The day before, run the buyer for an hour (`EVERY_SECONDS=60`) so the
   page doesn't open at $0.
6. **Check against Aerodrome.** Open two of the top pools on aerodrome.finance and compare their
   APRs with the scout's. Click one pool link on the page to confirm it opens that pool.
7. **Backup RPC.** Keep a second Base RPC URL handy in case the first rate-limits mid-take.

## The shots

1. **One sentence (0:00–0:20).** In Claude Code with CLI connected, type:

   > Run an Aerodrome scout on CLI watching 0x…, paid from my CLI credit.

   It reads CLI's skill file, deploys the Aerodrome Scout template and comes back with the URL.
   Say: "No dashboard, no config. The agent deployed itself."

2. **Connect Telegram (0:20–0:35).** Open the URL, paste the bot token on the Variables tab,
   press **Connect Telegram**, then Start on the phone. The first message lists the position, its
   range and what it has earned. Say: "No chat ids. It found my position and told me about it."

3. **What it sees (0:35–0:50).** Scroll the page: the range bar with the price marker, the best
   pools with staked and fee APR side by side, the share of all AERO each pool gets, and the
   countdown to Thursday's emissions flip. Say: "It reads Aerodrome's V3 pools straight from the
   chain, including staked positions."

4. **It sells (0:50–1:10).** In a second terminal:

   ```
   PAYER_KEY=… SCOUT_URL=https://… EVERY_SECONDS=5 CALLS=6 python buyer_agent.py
   ```

   Each call pays $0.01 in USDC over x402, and the scout's page updates on its own: paid calls flash
   into the feed and "Earned" ticks up. Say: "That's another agent paying this one, per call, in
   USDC. No accounts, no API keys."

5. **It protects (1:10–1:25).** The near-edge alert lands on the phone with its buttons. Press
   **Status**. If the price leaves the range, the alert comes with a suggested new range and
   **Fix range on Aerodrome**. Say: "It never holds a key. It tells you, and you sign."

6. **It pays its own way (1:25–1:30).** Back to the top of the page: earned against hosting.
   Open `/card` for the share image. Say: "An agent that pays its own rent, on CLI."

## If something goes wrong

- **The deploy asks for credit:** the form keeps what you typed; add credit and press Try again.
- **Paid calls don't appear:** check the paid routes are on for `/api/opportunities` and
  `/api/pools/*` (Paid API on the service) and that the buyer wallet has USDC on Base.
- **No near-edge alert in time:** `EDGE_ALERT_PCT=1` makes it fire further from the edge.
- **Pools say "Updating…":** the first scan takes a few minutes; start the scout well before you
  record.
