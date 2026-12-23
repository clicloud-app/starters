import { test } from "node:test";
import assert from "node:assert/strict";
import { makePortfolio, parseWallets, page, COMMON } from "./server.js";
import { gecko } from "./gecko.js";

const A = "0x" + "1".repeat(40), B = "0x" + "2".repeat(40);
const USDC = COMMON[0][1].toLowerCase(), WETH = "0x4200000000000000000000000000000000000006";

test("reads labelled wallets", () => {
  assert.deepEqual(parseWallets(`Main:${A}, ${B}, junk`).map((w) => w.label), ["Main", "Wallet 2"]);
});

test("values each wallet from chain balances and CoinGecko prices, and alerts on a big day", async () => {
  // Wallet A: 1 ETH and 500 USDC. Wallet B: nothing.
  const c = {
    async multicall({ contracts }) {
      return contracts.map((k) => {
        if (k.functionName === "symbol") return { result: "SYM" };
        if (k.functionName === "decimals") return { result: k.address.toLowerCase() === USDC ? 6 : 18 };
        return { result: k.args[0] === A && k.address.toLowerCase() === USDC ? 500_000_000n : 0n };
      });
    },
    async getBalance({ address }) { return address === A ? 10n ** 18n : 0n; },
  };
  let asked;
  const fetchFn = async (url) => { asked = url; return { ok: true, status: 200, text: async () => JSON.stringify({ data: { attributes: { token_prices: { [WETH]: "3000", [USDC]: "1" }, h24_price_change_percentage: { [WETH]: "10", [USDC]: "0" } } } }) }; };
  const sent = [];
  const env = { WALLETS: `Main:${A},Spare:${B}`, ALERT_PCT: "5" };
  const p = makePortfolio(env, { g: gecko(env, fetchFn), c, send: async (t) => sent.push(t) });
  await p.check();
  assert.equal(p.state.error, null);
  assert.match(asked, /token_price\/0x4200000000000000000000000000000000000006,0x833589/i); // only what's held
  assert.equal(p.state.total, 3500);
  assert.deepEqual(p.state.wallets[0].rows.map((r) => r.symbol), ["ETH", "USDC"]);
  assert.ok(p.state.change24h > 8 && p.state.change24h < 9); // 3500 vs 2727.27 + 500
  assert.equal(sent.length, 1);
  assert.match(page(p), /\$3,500.00/);
});

test("says what to set when there are no wallets", async () => {
  const p = makePortfolio({}, { g: gecko({}, async () => ({})), c: {} });
  await p.check();
  assert.match(p.state.error, /Set WALLETS/);
});
