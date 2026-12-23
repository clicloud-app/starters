// A blog: every Markdown file in posts/ is a post, with an RSS feed at /feed.xml. No database.
// Each post starts with a front-matter block:  ---\ntitle: My post\ndate: 2026-12-01\nsummary: One line\n---
// Variables: SITE_TITLE, SITE_DESCRIPTION, SITE_URL (for the feed's links; the app's own URL if unset).
import { createServer } from "node:http";
import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";
import { marked } from "marked";

const dir = join(import.meta.dirname, "posts");
const title = process.env.SITE_TITLE || "My blog";
const description = process.env.SITE_DESCRIPTION || "Notes, updates and ideas.";
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

/** Reads front matter (simple key: value lines) and the Markdown body. */
export function parsePost(slug, text) {
  const m = text.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/);
  const meta = {};
  if (m) for (const line of m[1].split(/\r?\n/)) { const i = line.indexOf(":"); if (i > 0) meta[line.slice(0, i).trim()] = line.slice(i + 1).trim(); }
  const date = /^\d{4}-\d{2}-\d{2}$/.test(meta.date ?? "") ? meta.date : "1970-01-01";
  return { slug, title: meta.title || slug, date, summary: meta.summary || "", draft: meta.draft === "true", body: m ? m[2] : text };
}

export async function loadPosts() {
  const files = (await readdir(dir)).filter((f) => f.endsWith(".md") && /^[a-z0-9-]+\.md$/.test(f));
  const posts = await Promise.all(files.map(async (f) => parsePost(f.slice(0, -3), await readFile(join(dir, f), "utf8"))));
  return posts.filter((p) => !p.draft).sort((a, b) => b.date.localeCompare(a.date));
}

const fmt = (d) => new Date(`${d}T00:00:00Z`).toLocaleDateString("en", { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" });
const page = (inner, t = title) => `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${esc(t)}</title>
<link rel="alternate" type="application/rss+xml" title="${esc(title)}" href="/feed.xml"><meta name="description" content="${esc(description)}">
<style>body{margin:0;font:18px/1.7 Georgia,'Iowan Old Style',serif;background:#fbfaf7;color:#222}main{max-width:680px;margin:0 auto;padding:48px 22px}header a{color:inherit;text-decoration:none}header h1{font-size:1.5rem;margin:0}header p{margin:4px 0 40px;color:#666;font-size:16px}article{margin-bottom:36px}h2{font-size:1.45rem;line-height:1.25;margin:0 0 4px}h2 a{color:inherit}time{color:#777;font-size:15px;font-family:system-ui,sans-serif}pre{background:#f0eee8;padding:14px;overflow:auto;border-radius:6px;font-size:15px}code{font-size:.9em}img{max-width:100%}a{color:#1d4ed8}footer{margin-top:60px;color:#888;font:14px system-ui,sans-serif}</style></head>
<body><main><header><a href="/"><h1>${esc(title)}</h1></a><p>${esc(description)}</p></header>${inner}<footer><a href="/feed.xml">RSS</a></footer></main></body></html>`;

export async function handle(req, res, origin) {
  const path = new URL(req.url, "http://x").pathname;
  const html = (status, body) => res.writeHead(status, { "content-type": "text/html; charset=utf-8" }).end(body);
  if (path === "/health") return res.end("ok");
  const posts = await loadPosts();
  if (path === "/") return html(200, page(posts.map((p) => `<article><h2><a href="/${p.slug}">${esc(p.title)}</a></h2><time datetime="${p.date}">${fmt(p.date)}</time>${p.summary ? `<p>${esc(p.summary)}</p>` : ""}</article>`).join("") || "<p>No posts yet. Add a Markdown file to posts/.</p>"));
  if (path === "/feed.xml") {
    const items = posts.slice(0, 30).map((p) => `<item><title>${esc(p.title)}</title><link>${origin}/${p.slug}</link><guid>${origin}/${p.slug}</guid><pubDate>${new Date(`${p.date}T00:00:00Z`).toUTCString()}</pubDate><description>${esc(p.summary)}</description></item>`).join("");
    return res.writeHead(200, { "content-type": "application/rss+xml; charset=utf-8" }).end(`<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>${esc(title)}</title><link>${origin}</link><description>${esc(description)}</description>${items}</channel></rss>`);
  }
  const post = posts.find((p) => `/${p.slug}` === path);
  if (post) return html(200, page(`<article><h2>${esc(post.title)}</h2><time datetime="${post.date}">${fmt(post.date)}</time>${marked.parse(post.body)}</article><p><a href="/">← All posts</a></p>`, `${post.title} · ${title}`));
  return html(404, page(`<h2>Not found</h2><p><a href="/">All posts</a></p>`));
}

if (process.argv[1] === import.meta.filename) {
  createServer((req, res) => {
    const origin = (process.env.SITE_URL || `https://${req.headers["x-forwarded-host"] || req.headers.host}`).replace(/\/$/, "");
    handle(req, res, origin).catch((e) => { console.error(e); res.writeHead(500).end("Something went wrong"); });
  }).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
