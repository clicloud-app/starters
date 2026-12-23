import { test } from "node:test";
import assert from "node:assert/strict";
import { parseLinks, render } from "./server.js";

test("keeps only safe links", () => {
  assert.deepEqual(parseLinks("X|https://x.com/me; Bad|javascript:alert(1); Mail|mailto:a@b.co;|https://no-label"), [
    { label: "X", url: "https://x.com/me" },
    { label: "Mail", url: "mailto:a@b.co" },
  ]);
});

test("renders escaped name and links, ignores a bad accent", () => {
  const html = render({ NAME: "<Ada>", BIO: "Builder", LINKS: "Site|https://ada.dev", ACCENT: "red;}body{x" });
  assert.match(html, /&lt;Ada&gt;/);
  assert.match(html, /href="https:\/\/ada.dev"/);
  assert.match(html, /#111827/);
});
