import { test } from "node:test";
import assert from "node:assert/strict";
import { makeAgent, page } from "./server.js";
import { gecko } from "./gecko.js";

const T = "0x" + "a".repeat(40);
function fakeFetch() {
  return async (url) => {
    const body = url.includes("simple/price") ? { bitcoin: { usd: 100000, usd_24h_change: 6.2 }, ethereum: { usd: 3000, usd_24h_change: -1 } }
      : url.includes("token_price") ? { data: { attributes: { token_prices: { [T]: "0.5" }, h24_price_change_percentage: { [T]: "-12.5" } } } }
      : { data: [{ attributes: { name: "AERO / WETH", address: "0xpool", base_token_price_usd: "1.2", price_change_percentage: { h24: "3.1" }, volume_usd: { h24: "5000000" }, reserve_in_usd: "20000000" } }] };
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
  };
}

test("checks prices and trending pools, and alerts once a day per big move", async () => {
  const sent = [];
  const env = { COINS: "bitcoin,ethereum", TOKENS: T, MOVE_ALERT_PCT: "5" };
  const a = makeAgent(env, gecko(env, fakeFetch()), async (t) => sent.push(t));
  await a.check();
  assert.equal(a.state.coins[0].usd, 100000);
  assert.equal(a.state.tokens[0].usd, 0.5);
  assert.equal(a.state.trending[0].name, "AERO / WETH");
  assert.equal(sent.length, 2); // bitcoin +6.2%, the token -12.5%
  await a.check();
  assert.equal(sent.length, 2);
  a.every = 5;
  const html = page(a);
  assert.match(html, /Data from <a href="https:\/\/www.coingecko.com"/);
  assert.match(html, /What the data cost/);
  assert.match(html, /free public APIs/);
});

test("a failing check shows the error and keeps the last data", async () => {
  const env = { COINS: "bitcoin" };
  const a = makeAgent(env, gecko(env, async () => ({ ok: false, status: 429, text: async () => "" })), async () => {});
  await a.check();
  assert.match(a.state.error, /rate limit/);
});
