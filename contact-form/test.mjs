import { test } from "node:test";
import assert from "node:assert/strict";
import { Readable } from "node:stream";
import { makeHandler, validate, rateLimiter } from "./server.js";

const call = (h, method, path, body = "") => new Promise((ok) => {
  const req = Object.assign(Readable.from(body ? [body] : []), { method, url: path, headers: { "x-forwarded-for": "1.2.3.4" } });
  const res = { status: 0, body: "", writeHead(s) { this.status = s; return this; }, end(b = "") { this.body = String(b); ok(this); } };
  h(req, res);
});

test("validates, traps bots and rate-limits", () => {
  assert.equal(validate(new URLSearchParams("name=A&email=a@b.co&message=hi")).ok, true);
  assert.equal(validate(new URLSearchParams("name=A&email=bad&message=hi")).ok, false);
  assert.equal(validate(new URLSearchParams("name=A&email=a@b.co&message=hi&website=x")).spam, true);
  let t = 0;
  const allow = rateLimiter(2, () => t);
  assert.ok(allow("ip") && allow("ip") && !allow("ip"));
  t = 3_600_001;
  assert.ok(allow("ip"));
});

test("saves, emails, and lists a message", async () => {
  const saved = [];
  const mails = [];
  const db = { async query(sql, p) { if (sql.startsWith("INSERT")) saved.push(p); return { rows: saved.map(([name, email, message]) => ({ at: new Date(), name, email, message })) }; } };
  const h = makeHandler(db, { ADMIN_KEY: "pw" }, { mail: async (_e, m) => mails.push(m) });
  const r = await call(h, "POST", "/send", "name=Ada&email=ada%40x.dev&message=Hello%3Cb%3E");
  assert.equal(r.status, 200);
  assert.equal(saved.length, 1);
  assert.equal(mails[0].replyTo, "ada@x.dev");
  const admin = await call(h, "GET", "/admin?key=pw");
  assert.match(admin.body, /Hello&lt;b&gt;/);
  assert.equal((await call(h, "POST", "/send", "name=&email=x&message=")).status, 400);
});
