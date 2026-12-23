import { test } from "node:test";
import assert from "node:assert/strict";
import { gather, plainBrief, aiBrief, makeBrief, page, SCHEMA } from "./server.js";
import { gecko } from "./gecko.js";

const cgFetch = async (url) => ({ ok: true, status: 200, text: async () => JSON.stringify(url.includes("simple/price")
  ? { bitcoin: { usd: 98000, usd_24h_change: 2.1, usd_market_cap: 1.9e12 }, ethereum: { usd: 3400, usd_24h_change: -0.8, usd_market_cap: 4e11 } }
  : { data: [{ attributes: { name: "AERO / WETH", price_change_percentage: { h24: "7.5" }, volume_usd: { h24: "12000000" }, reserve_in_usd: "40000000" } }] }) });

test("gathers the day's numbers and writes a plain brief", async () => {
  const d = await gather(gecko({}, cgFetch), { COINS: "bitcoin,ethereum" });
  assert.deepEqual(d.coins.map((c) => c.id), ["bitcoin", "ethereum"]);
  const text = plainBrief(d);
  assert.match(text, /bitcoin: \$98,000.00 \(\+2.10% 24h\)[\s\S]*AERO \/ WETH: \+7.50%[\s\S]*Not financial advice/);
});

test("the AI brief uses only the data, and drops settings a provider refuses", async () => {
  const bodies = [];
  const fetchFn = async (_u, init) => { const b = JSON.parse(init.body); bodies.push(b); return "temperature" in b ? { ok: false, status: 400, json: async () => ({ error: { message: "`temperature` is deprecated for this model." } }) } : { ok: true, json: async () => ({ choices: [{ message: { content: "Bitcoin rose 2.1%. Data: CoinGecko. Not financial advice." } }] }) }; };
  const d = await gather(gecko({}, cgFetch), {});
  assert.match(await aiBrief({ OPENAI_API_KEY: "k" }, d, fetchFn), /Bitcoin rose/);
  assert.match(bodies[1].messages[0].content, /don't invent news/);
  assert.equal(await aiBrief({}, d, fetchFn), null);
});

test("writes once a day after the brief hour, posts it, and keeps an archive", { skip: !process.env.TEST_DATABASE_URL }, async () => {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.TEST_DATABASE_URL });
  await db.query("DROP TABLE IF EXISTS briefs");
  await db.query(SCHEMA);
  const sent = [];
  const b = makeBrief(db, { BRIEF_HOUR_UTC: "13" }, { g: gecko({}, cgFetch), send: async (t) => sent.push(t) });
  b.db = db;
  await b.tick(new Date("2026-12-23T12:00:00Z"));
  assert.equal(sent.length, 0);
  await b.tick(new Date("2026-12-23T14:00:00Z"));
  await b.tick(new Date("2026-12-23T15:00:00Z"));
  assert.equal(sent.length, 1);
  assert.match(await page(b, {}), /Market Brief[\s\S]*data only[\s\S]*bitcoin/);
  await db.end();
});
