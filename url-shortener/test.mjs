import { test } from "node:test";
import assert from "node:assert/strict";
import { Readable } from "node:stream";
import { makeHandler, validCode, validUrl } from "./server.js";

function fakeDb() {
  const links = new Map();
  return {
    links,
    async query(sql, p = []) {
      if (sql.startsWith("INSERT")) { if (links.has(p[0])) return { rows: [] }; links.set(p[0], { url: p[1], clicks: 0 }); return { rows: [{ code: p[0] }] }; }
      if (sql.startsWith("UPDATE")) { const l = links.get(p[0]); if (!l) return { rows: [] }; l.clicks++; return { rows: [{ url: l.url }] }; }
      return { rows: [...links].map(([code, l]) => ({ code, ...l })) };
    },
  };
}
const call = (h, method, path, body = "") => new Promise((ok) => {
  const req = Object.assign(Readable.from(body ? [body] : []), { method, url: path, headers: {} });
  const res = { status: 0, headers: {}, body: "", writeHead(s, hd) { this.status = s; this.headers = hd ?? {}; return this; }, end(b = "") { this.body = String(b); ok(this); } };
  h(req, res);
});

test("validates codes and urls", () => {
  assert.ok(validCode("launch") && !validCode("admin") && !validCode("a") && !validCode("a b"));
  assert.ok(validUrl("https://x.com/a") && !validUrl("javascript:alert(1)") && !validUrl("nope"));
});

test("admin makes a link, the link redirects and counts", async () => {
  const db = fakeDb();
  const h = makeHandler(db, "secret-key");
  assert.doesNotMatch((await call(h, "GET", "/admin?key=wrong")).body, /Shorten/);
  const made = await call(h, "POST", "/admin", "key=secret-key&url=https%3A%2F%2Fexample.com%2Fpage&code=launch");
  assert.match(made.body, /Made \/launch/);
  assert.match((await call(h, "POST", "/admin", "key=secret-key&url=https%3A%2F%2Fexample.com&code=launch")).body, /taken/);
  assert.match((await call(h, "POST", "/admin", "key=secret-key&url=javascript%3Ax")).body, /doesn't look right/);
  const go = await call(h, "GET", "/launch");
  assert.equal(go.status, 302);
  assert.equal(go.headers.location, "https://example.com/page");
  assert.equal(db.links.get("launch").clicks, 1);
  assert.equal((await call(h, "GET", "/missing")).status, 404);
});

test("refuses /admin without ADMIN_KEY", async () => {
  assert.equal((await call(makeHandler(fakeDb(), ""), "GET", "/admin")).status, 503);
});
