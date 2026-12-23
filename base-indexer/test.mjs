import { test } from "node:test";
import assert from "node:assert/strict";
import { deltas, Indexer, SCHEMA, makeHandler } from "./server.js";

const A = "0x" + "a".repeat(40), B = "0x" + "b".repeat(40), Z = "0x0000000000000000000000000000000000000000";
const log = (block, i, from, to, value) => ({ blockNumber: BigInt(block), logIndex: i, transactionHash: "0x" + String(block).padStart(4, "0") + String(i).padStart(60, "0"), args: { from, to, value } });

test("deltas skip the zero address", () => {
  const d = deltas([log(1, 0, Z, A, 100n), log(2, 0, A, B, 30n)]);
  assert.deepEqual([d.get(A), d.get(B), d.has(Z)], [70n, 30n, false]);
});

// Runs against a real Postgres when TEST_DATABASE_URL is set (CI and local); skipped otherwise.
test("indexes transfers into Postgres once, even when a range is read twice", { skip: !process.env.TEST_DATABASE_URL }, async () => {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.TEST_DATABASE_URL });
  for (const t of ["transfers", "balances", "meta"]) await db.query(`DROP TABLE IF EXISTS ${t}`);
  for (const s of SCHEMA) await db.query(s);
  const logs = [log(101, 0, Z, A, 1000n), log(102, 1, A, B, 400n), log(103, 0, B, A, 400n), log(103, 1, A, B, 1n)];
  const fake = {
    async getBlockNumber() { return 110n; },
    async getLogs({ fromBlock, toBlock }) { return logs.filter((l) => l.blockNumber >= fromBlock && l.blockNumber <= toBlock); },
    async readContract({ functionName }) { return { decimals: 2, symbol: "TST", name: "Test" }[functionName]; },
  };
  const ix = new Indexer(db, { TOKEN_ADDRESS: "0x" + "c".repeat(40), START_BLOCK: "100", CONFIRMATIONS: "2" }, fake);
  assert.equal(await ix.step(), 4);
  assert.equal(await ix.meta("indexed_to"), "108");
  await ix.save(logs, 108n); // the same logs again change nothing
  const bal = Object.fromEntries((await db.query("SELECT address, balance::text FROM balances")).rows.map((r) => [r.address, r.balance]));
  assert.deepEqual(bal, { [A]: "999", [B]: "1" });

  const h = makeHandler(db, ix, { TOKEN_ADDRESS: "0x" + "c".repeat(40) });
  const get = (path) => new Promise((ok) => h({ url: path, headers: {} }, { writeHead(s) { this.s = s; return this; }, end(b) { ok({ status: this.s, body: b }); } }));
  // Sorted as numbers, not text: 99 must come after 999 and before 9.
  const C = "0x" + "c".repeat(40), D = "0x" + "d".repeat(40);
  await db.query("INSERT INTO balances (address, balance) VALUES ($1, 9900), ($2, 90)", [C, D]);
  const holders = JSON.parse((await get("/api/holders")).body).holders;
  assert.deepEqual(holders.map((x) => x.balance), ["99", "9.99", "0.9", "0.01"]);
  assert.equal(JSON.parse((await get(`/api/transfers?address=${B}`)).body).transfers.length, 3);
  assert.match((await get("/")).body, /Top holders/);
  await db.end();
});
