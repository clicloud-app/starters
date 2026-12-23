// A link-in-bio page: your name, a line about you, and your links. No database, no code to edit.
// Variables: NAME, BIO, LINKS ("Label|https://url" pairs separated by semicolons), AVATAR_URL (optional),
// ACCENT (a CSS colour, optional).
import { createServer } from "node:http";

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

/** "Label|https://url; Other|https://other" → [{label, url}], keeping only http(s), mailto: and tel: links. */
export function parseLinks(raw) {
  return String(raw || "")
    .split(";")
    .map((pair) => pair.split("|").map((s) => s.trim()))
    .filter(([label, url]) => label && url && /^(https?:\/\/|mailto:|tel:)/i.test(url))
    .slice(0, 30)
    .map(([label, url]) => ({ label, url }));
}

export function render(env) {
  const name = env.NAME || "Your name";
  const links = parseLinks(env.LINKS);
  const accent = /^(#[0-9a-f]{3,8}|[a-z]+)$/i.test(env.ACCENT || "") ? env.ACCENT : "#111827";
  const avatar = /^https:\/\//.test(env.AVATAR_URL || "") ? `<img src="${esc(env.AVATAR_URL)}" alt="" width="96" height="96">` : `<div class="mono" aria-hidden="true">${esc(name.trim()[0] || "?")}</div>`;
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${esc(name)}</title>
<meta property="og:title" content="${esc(name)}"><meta name="description" content="${esc(env.BIO || "")}">
<style>body{margin:0;min-height:100vh;font:17px/1.5 system-ui,sans-serif;background:#f4f4f0;color:#111;display:flex;justify-content:center}main{width:100%;max-width:440px;padding:56px 20px;text-align:center}img,.mono{width:96px;height:96px;border-radius:50%;object-fit:cover;margin:0 auto 16px;display:grid;place-items:center;background:${accent};color:#fff;font-size:40px;font-weight:700}h1{font-size:1.5rem;margin:0}p{color:#555;margin:6px 0 28px}a{display:block;padding:15px;margin:10px 0;border-radius:14px;background:#fff;border:1.5px solid ${accent};color:${accent};font-weight:600;text-decoration:none;transition:transform .12s}a:hover,a:focus-visible{transform:translateY(-2px)}a:focus-visible{outline:3px solid ${accent};outline-offset:2px}@media (prefers-reduced-motion:reduce){a{transition:none}}</style></head>
<body><main>${avatar}<h1>${esc(name)}</h1><p>${esc(env.BIO || "")}</p><nav>${links.map((l) => `<a href="${esc(l.url)}" rel="noopener">${esc(l.label)}</a>`).join("") || "<p>Add links in the LINKS variable.</p>"}</nav></main></body></html>`;
}

if (process.argv[1] === import.meta.filename) {
  createServer((req, res) => {
    const path = new URL(req.url, "http://x").pathname;
    if (path === "/health") return res.end("ok");
    if (path !== "/") return res.writeHead(302, { location: "/" }).end();
    res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "public, max-age=60" }).end(render(process.env));
  }).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
