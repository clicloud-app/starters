import { test } from "node:test";
import assert from "node:assert/strict";
import { score, makeScorer, page } from "./server.js";
import { gecko } from "./gecko.js";

const now = Date.parse("2026-12-23T19:00:00Z");
const tok = (over = {}) => ({ attributes: { address: "0xabc", name: "Good", symbol: "GOOD", price_usd: "1.5", fdv_usd: "100000000", market_cap_usd: "80000000", total_reserve_in_usd: "10000000", volume_usd: { h24: "5000000" }, ...over } });
const tx = (h1, h24) => ({ h1: { buys: h1, sells: 0 }, h24: { buys: h24, sells: 0 } });
const pool = (reserve, dex, ch = "4", t = tx(30, 400)) => ({ type: "pool", attributes: { reserve_in_usd: String(reserve), price_change_percentage: { h24: ch }, transactions: t }, relationships: { dex: { data: { id: dex } } } });

test("a deep, active, steady token scores high", () => {
  const r = score(tok(), [pool(6e6, "aerodrome"), pool(3e6, "uniswap"), pool(1e6, "uniswap")], now);
  assert.equal(r.score, 100);
  assert.equal(r.grade, "A");
  assert.equal(r.reasons.length, 6);
});

test("thin, wash-traded, stale, wild tokens score low, with the reasons", () => {
  const r = score(tok({ total_reserve_in_usd: "20000", volume_usd: { h24: "900000" }, market_cap_usd: null }), [pool(20000, "x", "-90", tx(0, 0))], now);
  assert.ok(r.score < 20, String(r.score));
  assert.match(r.reasons.map((x) => x.text).join(" "), /thin[\s\S]*wash trading[\s\S]*No trades in its top pools[\s\S]*No verified market cap/);
});

test("the API validates input, calls CoinGecko once per minute per token, and the page shows examples", async () => {
  let calls = 0;
  const fetchFn = async (url) => { calls++; assert.match(url, /\/networks\/base\/tokens\/0xabc0+1\?include=top_pools$/); return { ok: true, status: 200, text: async () => JSON.stringify({ data: tok(), included: [pool(6e6, "aerodrome")] }) }; };
  const s = makeScorer({}, gecko({}, fetchFn));
  const A = "0xabc0000000000000000000000000000000000001";
  const r = await s.scoreToken("base", A);
  assert.equal(r.symbol, "GOOD");
  await s.scoreToken("base", A);
  assert.equal(calls, 1);
  await assert.rejects(s.scoreToken("base", "not an address!"), /Use \/api\/score/);
  assert.match(page(s, [r, { id: "base:0xbad", error: "CoinGecko doesn't know that token." }]), /402 Payment Required[\s\S]*GOOD[\s\S]*doesn&#39;t know/);
});
