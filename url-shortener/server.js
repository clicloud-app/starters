// A link shortener: /admin makes short links (yours.app/launch → any URL) and shows how often each
// was opened. Variables: DATABASE_URL (CLI sets it), ADMIN_KEY (the password for /admin).
import { createServer } from "node:http";
import { randomBytes, timingSafeEqual } from "node:crypto";

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
export const SCHEMA = "CREATE TABLE IF NOT EXISTS links (code TEXT PRIMARY KEY, url TEXT NOT NULL, clicks BIGINT NOT NULL DEFAULT 0, created_at TIMESTAMPTZ NOT NULL DEFAULT now())";
const RESERVED = new Set(["admin", "health", "favicon.ico", "robots.txt"]);

export const validCode = (c) => /^[a-zA-Z0-9_-]{2,40}$/.test(c) && !RESERVED.has(c.toLowerCase());
export const validUrl = (u) => { try { const x = new URL(u); return (x.protocol === "https:" || x.protocol === "http:") && u.length <= 2000; } catch { return false; } };
export const newCode = () => randomBytes(5).toString("base64url").replace(/[-_]/g, "").slice(0, 6) || "x" + Date.now().toString(36);

const page = (body) => `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Short links</title>
<style>body{margin:0;font:16px/1.5 system-ui,sans-serif;background:#f6f7f9;color:#14161a}main{max-width:720px;margin:0 auto;padding:40px 20px}h1{margin:0 0 18px}form{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 24px}input{padding:11px;border:1px solid #cfd4dc;border-radius:8px;font:inherit}input[name=url]{flex:2;min-width:220px}input[name=code]{flex:1;min-width:120px}button{padding:11px 16px;border:0;border-radius:8px;background:#14161a;color:#fff;font:inherit;font-weight:600;cursor:pointer}table{width:100%;border-collapse:collapse;background:#fff;border-radius:8px}td,th{padding:10px;border-bottom:1px solid #eceef1;text-align:left;font-size:15px;word-break:break-all}th{font-size:13px;color:#667}.n{text-align:right;white-space:nowrap}.msg{padding:10px 12px;border-radius:8px;background:#fff4d6}</style></head><body><main>${body}</main></body></html>`;
const readForm = (req) => new Promise((ok) => { let b = ""; req.on("data", (c) => { b += c; if (b.length > 10_000) req.destroy(); }); req.on("end", () => ok(new URLSearchParams(b))); });

export function makeHandler(db, adminKey) {
  const isAdmin = (k) => !!adminKey && !!k && k.length === adminKey.length && timingSafeEqual(Buffer.from(k), Buffer.from(adminKey));
  const send = (res, status, body, type = "text/html; charset=utf-8") => res.writeHead(status, { "content-type": type }).end(body);
  const admin = async (res, key, msg = "") => {
    const { rows } = await db.query("SELECT code, url, clicks FROM links ORDER BY created_at DESC LIMIT 500");
    send(res, 200, page(`<h1>Short links</h1>${msg ? `<p class="msg">${msg}</p>` : ""}<form method="post" action="/admin"><input type="hidden" name="key" value="${esc(key)}"><input name="url" type="url" required placeholder="https://long-link.example/…" aria-label="Long URL"><input name="code" placeholder="name (optional)" aria-label="Short name"><button>Shorten</button></form>
<table><tr><th>Short</th><th>Goes to</th><th class="n">Opens</th></tr>${rows.map((r) => `<tr><td>/${esc(r.code)}</td><td>${esc(r.url)}</td><td class="n">${Number(r.clicks).toLocaleString()}</td></tr>`).join("")}</table>`));
  };
  return async (req, res) => {
    const url = new URL(req.url, "http://x");
    const path = url.pathname;
    if (path === "/health") return send(res, 200, "ok", "text/plain");
    if (path === "/") return send(res, 200, page(`<h1>Short links</h1><p>Nothing to see here. The owner manages links at <a href="/admin">/admin</a>.</p>`));
    if (path === "/admin") {
      const form = req.method === "POST" ? await readForm(req) : null;
      const key = form ? form.get("key") : url.searchParams.get("key");
      if (!adminKey) return send(res, 503, page(`<h1>Set ADMIN_KEY first</h1>`));
      if (!isAdmin(key)) return send(res, 200, page(`<h1>Short links</h1><form method="post" action="/admin"><input type="password" name="key" required placeholder="ADMIN_KEY" aria-label="Admin key"><button>Open</button></form>`));
      if (form && form.get("url")) {
        const target = form.get("url").trim();
        const code = (form.get("code") || "").trim() || newCode();
        if (!validUrl(target)) return admin(res, key, "That link doesn't look right. It must start with https:// or http://.");
        if (!validCode(code)) return admin(res, key, "Short names use 2–40 letters, digits, - or _.");
        const r = await db.query("INSERT INTO links (code, url) VALUES ($1, $2) ON CONFLICT DO NOTHING RETURNING code", [code, target]);
        return admin(res, key, r.rows.length ? `Made /${esc(code)}.` : `/${esc(code)} is taken. Pick another name.`);
      }
      return admin(res, key);
    }
    const code = decodeURIComponent(path.slice(1));
    if (validCode(code)) {
      const { rows } = await db.query("UPDATE links SET clicks = clicks + 1 WHERE code = $1 RETURNING url", [code]);
      if (rows.length) return res.writeHead(302, { location: rows[0].url, "cache-control": "no-store" }).end();
    }
    send(res, 404, page(`<h1>No such link</h1>`));
  };
}

if (process.argv[1] === import.meta.filename) {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.DATABASE_URL });
  await db.query(SCHEMA);
  const handle = makeHandler(db, process.env.ADMIN_KEY || "");
  createServer((req, res) => handle(req, res).catch((e) => { console.error(e); res.writeHead(500).end("Something went wrong"); })).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
