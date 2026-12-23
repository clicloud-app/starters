import { test } from "node:test";
import assert from "node:assert/strict";
import { Readable } from "node:stream";
import { makeHandler, cleanHeaders, pretty } from "./server.js";

function fakeDb() {
  const rows = [];
  return { rows, async query(sql, p = []) { if (sql.startsWith("INSERT")) rows.push({ id: rows.length + 1, at: new Date(), method: p[0], path: p[1], headers: p[2], body: p[3] }); return { rows: sql.startsWith("SELECT") ? [...rows].reverse() : [] }; } };
}
const call = (h, method, path, body = "", headers = {}) => new Promise((ok) => {
  const req = Object.assign(Readable.from(body ? [Buffer.from(body)] : []), { method, url: path, headers });
  const res = { status: 0, body: "", writeHead(s) { this.status = s; return this; }, end(b = "") { this.body = String(b); ok(this); } };
  h(req, res);
});

test("stores a webhook only at the secret path, without credentials", async () => {
  const db = fakeDb();
  const h = makeHandler(db, { token: "tok123", adminKey: "admin-pass" });
  assert.equal((await call(h, "POST", "/hook/wrong", "{}")).status, 404);
  const ok = await call(h, "POST", "/hook/tok123/stripe?x=1", '{"type":"charge.succeeded"}', { authorization: "Bearer s3cret", "stripe-signature": "t=1" });
  assert.equal(ok.status, 200);
  assert.equal(db.rows[0].path, "/stripe?x=1");
  assert.doesNotMatch(db.rows[0].headers, /s3cret/);
  assert.match(db.rows[0].headers, /stripe-signature/);
  const inbox = await call(h, "GET", "/inbox?key=admin-pass", "", { host: "inbox.example" });
  assert.match(inbox.body, /charge.succeeded/);
  assert.doesNotMatch((await call(h, "GET", "/inbox?key=nope")).body, /charge.succeeded/);
});

test("helpers", () => {
  assert.deepEqual(cleanHeaders({ Cookie: "a", "x-api-key": "k", "content-type": "j" }), { "content-type": "j" });
  assert.equal(pretty('{"a":1}'), '{\n  "a": 1\n}');
  assert.equal(pretty("plain"), "plain");
});
