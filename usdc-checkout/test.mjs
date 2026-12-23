import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { Readable } from "node:stream";
import { createHmac } from "node:crypto";
import { encodeFunctionData, parseAbi } from "viem";
import { uniqueUnits, usd, Checkout, SCHEMA, makeHandler, payPage } from "./server.js";

const ME = "0x" + "1".repeat(40), PAYER = "0x" + "2".repeat(40);

test("unique amounts stay under one cent above the price", () => {
  assert.equal(uniqueUnits("25", () => 4817), 25_004_817n);
  assert.equal(usd(uniqueUnits("0.5", () => 1)), "0.500001");
  for (const bad of ["-1", "0", "1.234", "abc", "99999999"]) assert.throws(() => uniqueUnits(bad), /amount/, bad);
});

test("the pay page's wallet transfer is a correct USDC transfer", () => {
  const html = payPage({ RECEIVE_ADDRESS: ME }, { id: "abc123", units: 25_004_817n, status: "open", memo: "" });
  const want = encodeFunctionData({ abi: parseAbi(["function transfer(address,uint256)"]), functionName: "transfer", args: [ME, 25_004_817n] });
  assert.equal(want.slice(0, 10), "0xa9059cbb");
  assert.match(html, /25\.004817 USDC/);
  assert.match(html, new RegExp(ME));
});

test("settles a matching transfer once and signs the webhook", { skip: !process.env.TEST_DATABASE_URL }, async () => {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.TEST_DATABASE_URL });
  for (const t of ["invoices", "meta"]) await db.query(`DROP TABLE IF EXISTS ${t}`);
  for (const s of SCHEMA) await db.query(s);
  const hooks = [];
  const srv = createServer((req, res) => { let b = ""; req.on("data", (c) => (b += c)); req.on("end", () => { hooks.push({ b, sig: req.headers["x-signature"] }); res.end(); }); }).listen(0);
  const env = { RECEIVE_ADDRESS: ME, WEBHOOK_URL: `http://127.0.0.1:${srv.address().port}`, WEBHOOK_SECRET: "whsec", API_KEY: "api", ADMIN_KEY: "adm" };
  let logs = [];
  const fake = { async getBlockNumber() { return 1000n; }, async getLogs() { return logs; } };
  const co = new Checkout(db, env, fake);
  const inv = await co.create("25.00", "Order 7");
  const wrong = { args: { from: PAYER, to: ME, value: BigInt(inv.units) + 1n }, transactionHash: "0x01" };
  const right = { args: { from: PAYER, to: ME, value: BigInt(inv.units) }, transactionHash: "0x02" };
  logs = [wrong, right, { ...right }];
  const paid = await co.step();
  assert.equal(paid.length, 1);
  const after = await co.get(inv.id);
  assert.deepEqual([after.status, after.paid_tx, after.paid_from], ["paid", "0x02", PAYER]);
  assert.equal(hooks.length, 1);
  assert.equal(hooks[0].sig, createHmac("sha256", "whsec").update(hooks[0].b).digest("hex"));

  const h = makeHandler(co, env);
  const call = (method, path, body, headers = {}) => new Promise((ok) => {
    const req = Object.assign(Readable.from(body ? [Buffer.from(body)] : []), { method, url: path, headers: { host: "pay.example", ...headers } });
    h(req, { writeHead(s) { this.s = s; return this; }, end(b) { ok({ status: this.s, body: b }); } });
  });
  assert.equal((await call("POST", "/api/invoices", '{"amount":"5"}', { authorization: "Bearer nope" })).status, 401);
  const made = await call("POST", "/api/invoices", '{"amount":"5","memo":"x"}', { authorization: "Bearer api" });
  assert.equal(made.status, 201);
  assert.match(JSON.parse(made.body).url, /^https:\/\/pay.example\/pay\//);
  assert.equal(JSON.parse((await call("GET", `/api/invoices/${inv.id}`)).body).status, "paid");
  assert.match((await call("GET", `/pay/${inv.id}`)).body, /Paid ✓/);
  srv.close();
  await db.end();
});

