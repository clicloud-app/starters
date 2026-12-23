import { test } from "node:test";
import assert from "node:assert/strict";
import { parsePost, loadPosts, handle } from "./server.js";

const call = (path) => new Promise((ok) => {
  const res = { status: 0, headers: {}, body: "", writeHead(s, h) { this.status = s; this.headers = h ?? {}; return this; }, end(b = "") { this.body = String(b); ok(this); } };
  handle({ url: path, headers: {} }, res, "https://blog.example");
});

test("reads front matter and keeps drafts out", () => {
  const p = parsePost("x", "---\ntitle: Hi\ndate: 2026-01-02\nsummary: S\n---\n# Body");
  assert.deepEqual([p.title, p.date, p.summary, p.body.trim()], ["Hi", "2026-01-02", "S", "# Body"]);
  assert.equal(parsePost("x", "---\ntitle: D\ndraft: true\n---\n").draft, true);
  assert.equal(parsePost("y", "no front matter").title, "y");
});

test("lists posts, renders one, and serves the feed", async () => {
  assert.ok((await loadPosts()).some((p) => p.slug === "hello-world"));
  assert.match((await call("/")).body, /Hello, world/);
  const post = await call("/hello-world");
  assert.equal(post.status, 200);
  assert.match(post.body, /<h2 id="writing-a-post">|<h2>Writing a post/);
  assert.match((await call("/feed.xml")).body, /<link>https:\/\/blog.example\/hello-world<\/link>/);
  assert.equal((await call("/nope")).status, 404);
  assert.equal((await call("/health")).body, "ok");
});
