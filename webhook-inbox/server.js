// A webhook inbox: point any service's webhook at /hook/<INBOX_TOKEN> and read what arrived at /inbox.
// Handy for testing Stripe, GitHub or Shopify webhooks before you write the code that handles them.
// Keeps the newest 500 requests. Variables: DATABASE_URL (CLI sets it), INBOX_TOKEN (the secret part
// of the webhook URL), ADMIN_KEY (the password for /inbox).
import { createServer } from "node:http";
import { timingSafeEqual } from "node:crypto";

export const SCHEMA = "CREATE TABLE IF NOT EXISTS hooks (id BIGSERIAL PRIMARY KEY, at TIMESTAMPTZ NOT NULL DEFAULT now(), method TEXT NOT NULL, path TEXT NOT NULL, headers JSONB NOT NULL, body TEXT NOT NULL)";
const KEEP = 500;
const MAX_BODY = 256 * 1024;
// Never stored: they could let someone reuse the sender's credentials.
const DROP_HEADERS = new Set(["authorization", "cookie", "proxy-authorization", "x-api-key"]);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const same = (a, b) => !!a && !!b && a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));

export const cleanHeaders = (h) => Object.fromEntries(Object.entries(h).filter(([k]) => !DROP_HEADERS.has(k.toLowerCase())));
export function pretty(body) { try { return JSON.stringify(JSON.parse(body), null, 2); } catch { return body; } }

const readRaw = (req) => new Promise((ok, no) => { const parts = []; let n = 0; req.on("data", (c) => { n += c.length; if (n > MAX_BODY) { no(new Error("too big")); req.destroy(); } else parts.push(c); }); req.on("end", () => ok(Buffer.concat(parts).toString("utf8"))); });
const page = (body) => `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Webhook inbox</title>
<style>body{margin:0;font:15px/1.5 system-ui,sans-serif;background:#0f1115;color:#e7e9ee}main{max-width:900px;margin:0 auto;padding:32px 18px}a{color:#8ab4ff}details{background:#181b22;border:1px solid #262a33;border-radius:8px;margin:8px 0}summary{padding:10px 12px;cursor:pointer}summary b{display:inline-block;min-width:58px}pre{margin:0;padding:12px;overflow:auto;border-top:1px solid #262a33;font-size:13px;white-space:pre-wrap;word-break:break-word}code{background:#181b22;padding:2px 6px;border-radius:4px}input{padding:10px;border-radius:8px;border:1px solid #333;background:#181b22;color:inherit;font:inherit}button{padding:10px 14px;border:0;border-radius:8px;background:#8ab4ff;color:#0f1115;font:inherit;font-weight:600}</style></head><body><main>${body}</main></body></html>`;

export function makeHandler(db, { token, adminKey }) {
  const send = (res, status, body, type = "text/html; charset=utf-8") => res.writeHead(status, { "content-type": type }).end(body);
  return async (req, res) => {
    const url = new URL(req.url, "http://x");
    const path = url.pathname;
    if (path === "/health") return send(res, 200, "ok", "text/plain");
    if (path.startsWith("/hook/")) {
      if (!token || !same(path.split("/")[2] ?? "", token)) return send(res, 404, "Not found", "text/plain");
      let body;
      try { body = await readRaw(req); } catch { return send(res, 413, "Too large", "text/plain"); }
      const rest = path.split("/").slice(3).join("/");
      await db.query("INSERT INTO hooks (method, path, headers, body) VALUES ($1, $2, $3, $4)", [req.method, "/" + rest + url.search, JSON.stringify(cleanHeaders(req.headers)), body]);
      await db.query(`DELETE FROM hooks WHERE id <= (SELECT id FROM hooks ORDER BY id DESC OFFSET ${KEEP} LIMIT 1)`);
      return send(res, 200, JSON.stringify({ ok: true }), "application/json");
    }
    if (path === "/inbox") {
      const key = url.searchParams.get("key");
      if (!adminKey) return send(res, 503, page("<h1>Set ADMIN_KEY first</h1>"));
      if (!same(key ?? "", adminKey)) return send(res, 200, page(`<h1>Webhook inbox</h1><form><input type="password" name="key" placeholder="ADMIN_KEY" aria-label="Admin key"> <button>Open</button></form>`));
      const { rows } = await db.query("SELECT id, at, method, path, headers, body FROM hooks ORDER BY id DESC LIMIT 100");
      const host = req.headers["x-forwarded-host"] || req.headers.host || "your-app";
      return send(res, 200, page(`<h1>Webhook inbox</h1><p>Send webhooks to <code>https://${esc(host)}/hook/&lt;INBOX_TOKEN&gt;</code> (the token is in the app's variables). ${rows.length} shown, newest first. <a href="?key=${encodeURIComponent(key)}">Refresh</a></p>` +
        rows.map((r) => `<details><summary><b>${esc(r.method)}</b> ${esc(r.path)} · ${new Date(r.at).toISOString().replace("T", " ").slice(0, 19)} UTC</summary><pre>${esc(JSON.stringify(typeof r.headers === "string" ? JSON.parse(r.headers) : r.headers, null, 2))}</pre><pre>${esc(pretty(r.body)) || "(empty body)"}</pre></details>`).join("")));
    }
    if (path === "/") return send(res, 200, page(`<h1>Webhook inbox</h1><p>The owner reads incoming webhooks at <a href="/inbox">/inbox</a>.</p>`));
    send(res, 404, "Not found", "text/plain");
  };
}

if (process.argv[1] === import.meta.filename) {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.DATABASE_URL });
  await db.query(SCHEMA);
  const handle = makeHandler(db, { token: process.env.INBOX_TOKEN || "", adminKey: process.env.ADMIN_KEY || "" });
  createServer((req, res) => handle(req, res).catch((e) => { console.error(e); res.writeHead(500).end("Something went wrong"); })).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
