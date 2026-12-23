import { test } from "node:test";
import assert from "node:assert/strict";
import { Readable } from "node:stream";
import { parseDataset, parseCsv, parseVerdict, route, agreement, finalOf, exportDataset, settings, makeModel, SCHEMA } from "./judge.js";
import { Judge, makeHandler } from "./server.js";

const cfg = settings({});

test("reads JSON Lines, JSON arrays and CSV", () => {
  assert.deepEqual(parseDataset('{"input":"a","label":"x"}\n{"text":"b","output":"y"}'), [{ input: "a", label: "x" }, { input: "b", label: "y" }]);
  assert.deepEqual(parseDataset('[{"prompt":"q","answer":{"k":1}}]'), [{ input: "q", label: '{"k":1}' }]);
  assert.deepEqual(parseCsv('input,label\n"Hello, ""you""",greeting\nbye,farewell\n'), [{ input: 'Hello, "you"', label: "greeting" }, { input: "bye", label: "farewell" }]);
  assert.throws(() => parseDataset(""), /empty/);
  assert.throws(() => parseDataset('{"input":"a"}\nnot json'), /Line 2/);
  assert.throws(() => parseDataset('[{"label":"x"}]'), /No items/);
});

test("reads the model's answer, and anything odd goes to a person", () => {
  assert.deepEqual(parseVerdict('{"verdict":"correct","correction":"neutral","reason":"Lukewarm.","confidence":0.82}'), { verdict: "correct", correction: "neutral", reason: "Lukewarm.", confidence: 0.82 });
  assert.equal(parseVerdict('```json\n{"verdict":"keep","confidence":2}\n```').confidence, 1);
  assert.equal(parseVerdict("nope").verdict, null);
  assert.equal(parseVerdict('{"verdict":"maybe","confidence":0.9}').confidence, 0);
});

test("routes unsure items to people, and samples confident ones blind", () => {
  assert.deepEqual(route({ verdict: "keep", confidence: 0.5 }, cfg, () => 0.99), { status: "review", sampled: false });
  assert.deepEqual(route({ verdict: null, confidence: 0 }, cfg, () => 0.99), { status: "review", sampled: false });
  assert.deepEqual(route({ verdict: "keep", confidence: 0.9 }, cfg, () => 0.05), { status: "review", sampled: true });
  assert.deepEqual(route({ verdict: "keep", confidence: 0.9 }, cfg, () => 0.5), { status: "judged", sampled: false });
});

test("the judge qualifies only after enough blind agreement, and people always win", () => {
  const small = settings({ MIN_SAMPLES: "3", QUALIFY_AT: "0.66" });
  const blind = (v, h, c, hc) => ({ sampled: true, verdict: v, human_verdict: h, correction: c, human_correction: hc });
  const rows = [blind("keep", "keep"), blind("discard", "discard"), blind("correct", "correct", "Neutral ", "neutral")];
  assert.deepEqual(agreement(rows.slice(0, 2), small), { checks: 2, agree: 2, rate: 1, qualified: false, needed: 1 });
  assert.equal(agreement(rows, small).qualified, true);
  assert.equal(agreement([...rows, blind("keep", "discard"), blind("keep", "discard")], small).qualified, false);
  const judged = { status: "judged", verdict: "keep", label: "pos" };
  assert.equal(finalOf(judged, false), null);
  assert.deepEqual(finalOf(judged, true), { verdict: "keep", label: "pos", source: "judge" });
  assert.deepEqual(finalOf({ ...judged, human_verdict: "correct", human_correction: "neg" }, true), { verdict: "correct", label: "neg", source: "person" });
});

test("exports kept and corrected items with a hashed report", () => {
  const rows = [
    { input: "a", label: "x", human_verdict: "keep" },
    { input: "b", label: "x", human_verdict: "correct", human_correction: "y" },
    { input: "c", label: "x", human_verdict: "discard" },
    { input: "d", label: "x", status: "review" },
  ];
  const { body, report } = exportDataset({ name: "t", rules: "r" }, rows, cfg);
  assert.equal(body, '{"input":"a","label":"x","decided_by":"person"}\n{"input":"b","label":"y","decided_by":"person"}\n');
  assert.deepEqual([report.keep, report.correct, report.discard, report.open], [1, 1, 1, 1]);
  assert.match(report.sha256, /^[0-9a-f]{64}$/);
});

test("asks the model with the rules and reads its JSON", async () => {
  let sent;
  const m = makeModel({ OPENAI_API_KEY: "k", AI_MODEL: "m" }, async (_u, init) => { sent = JSON.parse(init.body); return { ok: true, json: async () => ({ choices: [{ message: { content: '{"verdict":"keep","confidence":0.9,"reason":"ok"}' } }] }) }; });
  assert.equal((await m.judge("Be strict.", { input: "hi", label: "greeting" })).verdict, "keep");
  assert.match(sent.messages[1].content, /Rules:\nBe strict\.[\s\S]*Its label:\ngreeting/);
  assert.equal(sent.temperature, 0);
  assert.deepEqual(sent.response_format, { type: "json_object" });
});

test("asks again without JSON mode when a provider refuses it (Anthropic's OpenAI-compatible API)", async () => {
  const bodies = [];
  const m = makeModel({ OPENAI_API_KEY: "k" }, async (_u, init) => {
    const b = JSON.parse(init.body); bodies.push(b);
    if (b.response_format) return { ok: false, status: 400, json: async () => ({ error: { message: "response_format.type: Input should be 'json_schema'" } }) };
    if ("temperature" in b) return { ok: false, status: 400, json: async () => ({ error: { message: "`temperature` is deprecated for this model." } }) };
    return { ok: true, json: async () => ({ choices: [{ message: { content: 'Here you go: {"verdict":"discard","reason":"spam","confidence":0.95}' } }] }) };
  });
  assert.equal((await m.judge("r", { input: "x" })).verdict, "discard");
  await m.judge("r", { input: "y" });
  assert.deepEqual(bodies.map((b) => [!!b.response_format, "temperature" in b]), [[true, true], [false, true], [false, false], [false, false]]);
});

// The whole loop on a real Postgres when TEST_DATABASE_URL is set.
test("judges a dataset, routes to people, qualifies and exports", { skip: !process.env.TEST_DATABASE_URL }, async () => {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.TEST_DATABASE_URL });
  await db.query("DROP TABLE IF EXISTS items"); await db.query("DROP TABLE IF EXISTS datasets");
  for (const s of SCHEMA) await db.query(s);
  // The fake judge: confident on short inputs, unsure on long ones.
  const model = { ready: true, model: "fake", async judge(_r, it) { return it.input.length < 10 ? { verdict: "keep", correction: null, reason: "fine", confidence: 0.95 } : { verdict: "discard", correction: null, reason: "unsure", confidence: 0.4 }; } };
  const env = { ADMIN_KEY: "adm", REVIEW_KEY: "rev", SAMPLE_RATE: "1", MIN_SAMPLES: "2", QUALIFY_AT: "0.5" };
  const judge = new Judge(db, env, model);
  const { id } = await judge.addDataset("t", "Keep short things.", '{"input":"a","label":"x"}\n{"input":"bb","label":"x"}\n{"input":"a very long input","label":"x"}');
  assert.equal(await judge.step(10), 3);
  const call = (method, path, body = "") => new Promise((ok) => {
    const req = Object.assign(Readable.from(body ? [Buffer.from(body)] : []), { method, url: path, headers: { accept: "text/html" } });
    makeHandler(judge, env)(req, { writeHead(s) { this.s = s; return this; }, end(b) { ok({ status: this.s, body: String(b) }); } });
  });
  // The unsure one comes first and shows the judge's lean; the blind ones don't.
  let page = (await call("GET", "/review?key=rev")).body;
  assert.match(page, /The judge was unsure/);
  const item = (p) => p.match(/name="item" value="(\d+)"/)[1];
  await call("POST", "/review", `key=rev&item=${item(page)}&verdict=correct&correction=y`);
  page = (await call("GET", "/review?key=rev")).body;
  assert.match(page, /Blind check/);
  assert.doesNotMatch(page, /leaned/);
  const saved = (await call("POST", "/review", `key=rev&item=${item(page)}&verdict=keep`)).body;
  assert.match(saved, /The judge had said/);
  page = (await call("GET", "/review?key=rev")).body;
  await call("POST", "/review", `key=rev&item=${item(page)}&verdict=keep`);
  const s = await judge.summary(id);
  assert.deepEqual([s.agreement.checks, s.agreement.qualified], [2, true]);
  const exp = await call("GET", `/api/datasets/${id}/export?key=adm`);
  assert.equal(exp.body.trim().split("\n").length, 3);
  assert.equal((await call("GET", `/api/datasets/${id}/export?key=nope`)).status, 401);
  assert.match((await call("GET", "/admin?key=adm")).body, /Qualified/);
  // An item the judge couldn't answer goes back to it with "Judge again".
  const { id: d2 } = await judge.addDataset("t2", "r", '{"input":"zz","label":"x"}');
  await db.query("UPDATE items SET status = 'review', attempts = 3 WHERE dataset_id = $1", [d2]);
  assert.equal(await judge.retryFailed(d2), 1);
  assert.equal((await db.query("SELECT status FROM items WHERE dataset_id = $1", [d2])).rows[0].status, "pending");
  await db.end();
});
