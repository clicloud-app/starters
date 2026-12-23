import { test } from "node:test";
import assert from "node:assert/strict";
import { check, filters, makeRadar, page, SCHEMA } from "./server.js";
import { gecko } from "./gecko.js";

const now = Date.parse("2026-12-23T19:00:00Z");
const pool = (over = {}) => ({ name: "NEW / WETH", address: "0xpool1", pool_created_at: "2026-12-23T18:30:00Z", reserve_in_usd: "50000", base_token_price_usd: "0.01", fdv_usd: "900000", volume_usd: { h1: "20000" }, transactions: { h1: { buyers: 40, sellers: 12 } }, price_change_percentage: { h1: "35" }, ...over });

test("filters on age, liquidity, volume and buyers", () => {
  const f = filters({});
  assert.deepEqual(check(pool(), f, now), []);
  assert.deepEqual(check(pool({ reserve_in_usd: "100" }), f, now), ["liquidity"]);
  assert.deepEqual(check(pool({ pool_created_at: "2026-12-23T10:00:00Z", transactions: { h1: { buyers: 2 } } }), f, now), ["older than 120 min", "buyers"]);
});

test("announces a passing pool once, with the token's closer look", { skip: !process.env.TEST_DATABASE_URL }, async () => {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.TEST_DATABASE_URL });
  await db.query("DROP TABLE IF EXISTS radar");
  await db.query(SCHEMA);
  const fresh = new Date(Date.now() - 20 * 60_000).toISOString();
  const urls = [];
  const fetchFn = async (url) => {
    urls.push(url);
    const body = url.includes("new_pools")
      ? { data: [{ attributes: pool({ pool_created_at: fresh }), relationships: { base_token: { data: { id: "base_0xtoken" } } } }, { attributes: pool({ address: "0xpool2", reserve_in_usd: "10" }), relationships: {} }], included: [{ id: "base_0xtoken", type: "token", attributes: { address: "0xtoken", symbol: "NEW" } }] }
      : { data: { attributes: { symbol: "NEW", fdv_usd: "1000000", market_cap_usd: "400000", total_reserve_in_usd: "60000" } } };
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
  };
  const sent = [];
  const r = makeRadar(db, {}, { g: gecko({}, fetchFn), send: async (t) => sent.push(t) });
  await r.scan();
  await r.scan();
  assert.equal(sent.length, 1);
  assert.match(sent[0], /NEW \/ WETH[\s\S]*geckoterminal.com\/base\/pools\/0xpool1/);
  assert.ok(urls.some((u) => u.endsWith("/networks/base/tokens/0xtoken")));
  const [found] = await r.found();
  assert.deepEqual([found.marketCap, found.buyers1h], [400000, 40]);
  const html = await page(r);
  assert.match(html, /iframe title="Chart for NEW \/ WETH"/);
  assert.match(html, /Not financial advice/);
  await db.end();
});
