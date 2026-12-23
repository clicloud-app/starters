import { test } from "node:test";
import assert from "node:assert/strict";
import { makeHub, page, parseLinks } from "./server.js";
import { gecko } from "./gecko.js";

const A = "0x398BcB3B6140374F8abdf4b2e6599F2e5aE96174";
const body = {
  data: { attributes: { name: "CLI", symbol: "CLI", address: A.toLowerCase(), image_url: "https://img.example/cli.png", coingecko_coin_id: "cli", price_usd: "0.0021", fdv_usd: "2100000", market_cap_usd: "900000", total_reserve_in_usd: "300000", volume_usd: { h24: "45000" }, normalized_total_supply: "1000000000" } },
  included: [
    { type: "pool", attributes: { name: "CLI / WETH", address: "0xp1", reserve_in_usd: "250000", volume_usd: { h24: "40000" }, price_change_percentage: { h24: "-3.2" } }, relationships: { dex: { data: { id: "uniswap-v4-base" } } } },
    { type: "pool", attributes: { name: "CLI / USDC", address: "0xp2", reserve_in_usd: "50000", volume_usd: { h24: "5000" }, price_change_percentage: { h24: "-3.0" } }, relationships: { dex: { data: { id: "aerodrome" } } } },
  ],
};

test("links are https only", () => {
  assert.deepEqual(parseLinks("X|https://x.com/clidotcloud; Bad|javascript:alert(1)"), [{ label: "X", url: "https://x.com/clidotcloud" }]);
});

test("loads the token once a minute and renders price, stats, pools, chart and links", async () => {
  let calls = 0;
  const h = makeHub({ TOKEN_ADDRESS: A }, gecko({}, async (url) => { calls++; assert.match(url, /networks\/base\/tokens\/0x398B.*\?include=top_pools/); return { ok: true, status: 200, text: async () => JSON.stringify(body) }; }));
  const t = await h.load();
  await h.load();
  assert.equal(calls, 1);
  assert.deepEqual([t.pools[0].name, t.change24h, t.marketCap], ["CLI / WETH", -3.2, 900000]);
  const html = page(h, t, { ABOUT: "The agent-native cloud.", LINKS: "Website|https://clicloud.app", BUY_URL: "https://clicloud.app/swap" });
  assert.match(html, /\$0.00210/);
  assert.match(html, /href="https:\/\/www.coingecko.com\/en\/coins\/cli"/);
  assert.match(html, /geckoterminal.com\/base\/pools\/0xp1\?embed=1/);
  assert.match(html, /Buy CLI/);
});

test("asks for TOKEN_ADDRESS", async () => {
  await assert.rejects(makeHub({}, gecko({}, async () => ({}))).load(), /TOKEN_ADDRESS/);
});
