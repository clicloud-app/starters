import { test } from "node:test";
import assert from "node:assert/strict";
import { htmlToText, safeUrl, makeSummarizer } from "./server.js";

const long = "CLI is a cloud that AI agents run. It deploys apps, databases and websites from a chat.";

test("htmlToText and safeUrl", () => {
  assert.equal(htmlToText("<p>Hi &amp; bye</p><script>x()</script><p>Two</p>"), "Hi & bye\n Two");
  assert.ok(safeUrl("https://example.com/a"));
  for (const bad of ["http://localhost:3000", "http://127.0.0.1", "http://10.0.0.1", "http://api.internal", "ftp://x.com", "https://u:p@x.com", "http://[::1]"]) assert.equal(safeUrl(bad), null, bad);
});

test("summarizes text through the model and validates input", async () => {
  let asked;
  const fetchFn = async (_u, init) => { asked = JSON.parse(init.body); return { ok: true, json: async () => ({ choices: [{ message: { content: '{"summary":"Short.","points":["a","b"]}' } }] }) }; };
  const s = makeSummarizer({ OPENAI_API_KEY: "k" }, fetchFn);
  const r = await s({ text: long });
  assert.equal(r.status, 200);
  assert.deepEqual(r.body.points, ["a", "b"]);
  assert.equal(asked.messages[1].content, long);
  assert.equal((await s({ text: "short" })).status, 400);
  assert.equal((await s({ url: "http://localhost" })).status, 400);
  assert.equal((await makeSummarizer({})({ text: long })).status, 503);
});

test("reads a page when given a URL", async () => {
  const fetchFn = async (u, init) => (init.method === "POST" ? { ok: true, json: async () => ({ choices: [{ message: { content: '{"summary":"Page.","points":[]}' } }] }) } : { ok: true, text: async () => `<html><body><p>${long}</p></body></html>` });
  const r = await makeSummarizer({ OPENAI_API_KEY: "k" }, fetchFn)({ url: "https://example.com/post" });
  assert.equal(r.body.summary, "Page.");
});
