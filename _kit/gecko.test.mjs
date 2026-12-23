import { test } from "node:test";
import assert from "node:assert/strict";
import { gecko, sellsOverX402, usd, pct, notify } from "./gecko.js";

const ok = (body) => ({ ok: true, status: 200, text: async () => JSON.stringify(body), json: async () => body });

test("knows which endpoints CoinGecko sells over x402", () => {
  for (const p of ["simple/price", "/onchain/simple/networks/base/token_price/0xabc", "onchain/search/pools", "onchain/networks/base/trending_pools", "onchain/networks/base/tokens/0xabc"]) assert.ok(sellsOverX402(p), p);
  for (const p of ["onchain/networks/base/new_pools", "coins/markets", "onchain/networks/base/pools/0x1/ohlcv/day"]) assert.ok(!sellsOverX402(p), p);
});

test("an API key wins, with the right host and header", async () => {
  const seen = [];
  const g = gecko({ COINGECKO_API_KEY: "CG-x", COINGECKO_PLAN: "pro", CLI_PAY_URL: "https://pay", CLI_PAY_TOKEN: "t" }, async (u, init) => { seen.push([u, init.headers]); return ok({}); });
  await g.get("simple/price", { ids: "bitcoin", vs_currencies: "usd" });
  assert.equal(seen[0][0], "https://pro-api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd");
  assert.equal(seen[0][1]["x-cg-pro-api-key"], "CG-x");
  assert.match(g.mode, /pro/);
});

test("with CLI paying, x402 endpoints go through CLI and the cost is recorded; others stay free", async () => {
  const calls = [];
  const g = gecko({ CLI_PAY_URL: "https://api.cli/v1/outbound/fetch", CLI_PAY_TOKEN: "tok" }, async (u, init) => {
    calls.push([u, init]);
    if (u.startsWith("https://api.cli")) return { ok: true, status: 200, json: async () => ({ status: 200, body: JSON.stringify({ bitcoin: { usd: 1 } }), bodyEncoding: "utf8", paid: { amount: 5000, fee: 50 } }) };
    return ok({ data: [] });
  });
  assert.deepEqual(await g.get("simple/price", { ids: "bitcoin" }), { bitcoin: { usd: 1 } });
  const sent = JSON.parse(calls[0][1].body);
  assert.equal(sent.url, "https://pro-api.coingecko.com/api/v3/x402/simple/price?ids=bitcoin");
  assert.equal(calls[0][1].headers.authorization, "Bearer tok");
  await g.get("onchain/networks/base/new_pools");
  assert.equal(calls[1][0], "https://api.geckoterminal.com/api/v2/networks/base/new_pools");
  assert.deepEqual([g.totals.calls, g.totals.paid, g.totals.spentMicro], [2, 1, 5050]);
  assert.deepEqual(g.ledger.map((e) => e.via), ["free (GeckoTerminal)", "x402"]);
});

test("errors are recorded and explained", async () => {
  const g = gecko({}, async () => ({ ok: false, status: 429, text: async () => "slow down" }));
  await assert.rejects(g.get("simple/price"), /rate limit/);
  assert.equal(g.totals.failed, 1);
  // Paying fails and the free fallback is rate-limited too: the caller sees the fallback's error,
  // and the ledger keeps why paying failed.
  const p = gecko({ CLI_PAY_URL: "https://pay", CLI_PAY_TOKEN: "t" }, async (u) => String(u) === "https://pay"
    ? { ok: false, status: 403, json: async () => ({ error: { code: "SPEND_CAP_EXCEEDED", message: "Daily cap reached" } }) }
    : { ok: false, status: 429, text: async () => "slow down" });
  await assert.rejects(p.get("simple/price"), /rate limit/);
  assert.match(p.ledger[0].error, /Daily cap/);
});

test("formatting and notifications", async () => {
  assert.deepEqual([usd(1234.5), usd(0.00012345), pct(-1.234)], ["$1,234.50", "$0.000123", "-1.23%"]);
  const sent = [];
  const r = await notify({ TELEGRAM_BOT_TOKEN: "b", TELEGRAM_CHAT_ID: "1", DISCORD_WEBHOOK_URL: "https://discord.example/x" }, "hi", async (u, init) => { sent.push([u, JSON.parse(init.body)]); return { ok: true }; });
  assert.deepEqual(r, [["telegram", true], ["discord", true]]);
  assert.equal(sent[0][1].chat_id, "1");
});

test("falls back to the free APIs when CLI can't pay, and records why", async () => {
  const calls = [];
  const fetchFn = async (url, init) => {
    calls.push(String(url));
    if (String(url).startsWith("https://pay.example")) return new Response(JSON.stringify({ error: { code: "INSUFFICIENT_FUNDS", message: "No USDC in this project" } }), { status: 402 });
    return new Response(JSON.stringify({ bitcoin: { usd: 1 } }), { status: 200 });
  };
  const g = gecko({ CLI_PAY_URL: "https://pay.example/fetch", CLI_PAY_TOKEN: "t" }, fetchFn);
  const out = await g.get("simple/price", { ids: "bitcoin", vs_currencies: "usd" });
  assert.equal(out.bitcoin.usd, 1);
  assert.equal(calls.length, 2);
  assert.match(calls[1], /api\.coingecko\.com/);
  assert.equal(g.ledger[0].ok, true);
  assert.match(g.ledger[0].via, /as paying failed/);
  assert.match(g.ledger[0].error, /No USDC/);
  assert.equal(g.totals.paid, 0);
});

test("an uncharged 5xx from the x402 API falls back to the free API", async () => {
  const fetchFn = async (url) => String(url).startsWith("https://pay")
    ? { ok: true, status: 200, json: async () => ({ status: 502, body: "bad gateway", paid: null }) }
    : { ok: true, status: 200, text: async () => JSON.stringify({ data: [] }) };
  const g = gecko({ CLI_PAY_URL: "https://pay/fetch", CLI_PAY_TOKEN: "t" }, fetchFn);
  assert.deepEqual(await g.get("onchain/networks/base/trending_pools"), { data: [] });
  assert.match(g.ledger[0].via, /GeckoTerminal\), as paying failed/);
  assert.match(g.ledger[0].error, /answered 502/);
});
