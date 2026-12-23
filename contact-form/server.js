// A contact form: messages are saved to Postgres, emailed to you, and listed at /admin.
// Use the page as-is, or post to /send from your own site's form (fields: name, email, message).
// Variables: DATABASE_URL (CLI sets it), ADMIN_KEY (password for /admin), NOTIFY_EMAIL (where to send
// each message), EMAIL_FROM (an address on a domain added under the project's Email in CLI),
// CLI_EMAIL_URL and CLI_EMAIL_KEY (CLI sets them), SITE_TITLE, ALLOWED_ORIGIN (your site, to post from it).
import { createServer } from "node:http";
import { timingSafeEqual } from "node:crypto";

export const SCHEMA = "CREATE TABLE IF NOT EXISTS messages (id BIGSERIAL PRIMARY KEY, at TIMESTAMPTZ NOT NULL DEFAULT now(), name TEXT NOT NULL, email TEXT NOT NULL, message TEXT NOT NULL)";
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const same = (a, b) => !!a && !!b && a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));

/** Checks a submission; returns { ok, value } or { ok: false, error }. "website" is a hidden trap field bots fill in. */
export function validate(f) {
  const name = (f.get("name") || "").trim().slice(0, 120);
  const email = (f.get("email") || "").trim().toLowerCase();
  const message = (f.get("message") || "").trim();
  if (f.get("website")) return { ok: false, spam: true };
  if (!name) return { ok: false, error: "Add your name." };
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email) || email.length > 254) return { ok: false, error: "That email doesn't look right." };
  if (message.length < 2 || message.length > 5000) return { ok: false, error: "Write a message (up to 5,000 characters)." };
  return { ok: true, value: { name, email, message } };
}

/** At most `limit` sends per address per hour, kept in memory. */
export function rateLimiter(limit = 5, now = () => Date.now()) {
  const seen = new Map();
  return (ip) => { const t = now(); const recent = (seen.get(ip) || []).filter((x) => t - x < 3_600_000); recent.push(t); seen.set(ip, recent); return recent.length <= limit; };
}

export async function sendEmail(env, { subject, text, replyTo }) {
  const { CLI_EMAIL_URL: url, CLI_EMAIL_KEY: key, EMAIL_FROM: from, NOTIFY_EMAIL: to } = env;
  if (!url || !key || !from || !to) return false;
  const r = await fetch(url, { method: "POST", headers: { authorization: `Bearer ${key}`, "content-type": "application/json" }, body: JSON.stringify({ from, to, subject, text, replyTo }) }).catch(() => null);
  if (!r?.ok) console.error("email failed", r?.status);
  return !!r?.ok;
}

const readForm = (req) => new Promise((ok) => { let b = ""; req.on("data", (c) => { b += c; if (b.length > 20_000) req.destroy(); }); req.on("end", () => ok(new URLSearchParams(b))); });

export function makeHandler(db, env, { allow = rateLimiter(), mail = sendEmail } = {}) {
  const title = env.SITE_TITLE || "Get in touch";
  const page = (body) => `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${esc(title)}</title>
<style>body{margin:0;font:17px/1.55 system-ui,sans-serif;background:#f3f1ec;color:#1c1b19;display:grid;place-items:center;min-height:100vh}main{width:100%;max-width:520px;padding:32px 20px}h1{margin:0 0 6px;font-size:2rem}label{display:block;margin:14px 0 4px;font-weight:600;font-size:15px}input,textarea{width:100%;box-sizing:border-box;padding:12px;border:1px solid #d6d2c8;border-radius:10px;font:inherit;background:#fff}textarea{min-height:150px}button{margin-top:16px;padding:12px 20px;border:0;border-radius:10px;background:#1c1b19;color:#fff;font:inherit;font-weight:600;cursor:pointer}.trap{position:absolute;left:-9999px}.err{color:#a1260d}table{width:100%;border-collapse:collapse}td{padding:10px 0;border-bottom:1px solid #ddd8cc;vertical-align:top;font-size:15px}</style></head><body><main>${body}</main></body></html>`;
  const form = (err = "", v = {}) => page(`<h1>${esc(title)}</h1><p>Send a message and we'll reply by email.</p>${err ? `<p class="err">${esc(err)}</p>` : ""}<form method="post" action="/send"><label for="n">Name</label><input id="n" name="name" required maxlength="120" value="${esc(v.name || "")}"><label for="e">Email</label><input id="e" name="email" type="email" required value="${esc(v.email || "")}"><label for="m">Message</label><textarea id="m" name="message" required maxlength="5000">${esc(v.message || "")}</textarea><input class="trap" name="website" tabindex="-1" autocomplete="off" aria-hidden="true"><button>Send message</button></form>`);
  const send = (res, status, body, headers = {}) => res.writeHead(status, { "content-type": "text/html; charset=utf-8", ...headers }).end(body);
  return async (req, res) => {
    const url = new URL(req.url, "http://x");
    const cors = env.ALLOWED_ORIGIN && req.headers.origin === env.ALLOWED_ORIGIN ? { "access-control-allow-origin": env.ALLOWED_ORIGIN } : {};
    if (url.pathname === "/health") return res.end("ok");
    if (url.pathname === "/" && req.method === "GET") return send(res, 200, form());
    if (url.pathname === "/send" && req.method === "POST") {
      const ip = String(req.headers["x-forwarded-for"] || req.socket?.remoteAddress || "").split(",")[0].trim();
      const f = await readForm(req);
      const v = validate(f);
      if (v.spam) return send(res, 200, page(`<h1>Thanks</h1><p>Your message was sent.</p>`), cors);
      if (!v.ok) return send(res, 400, form(v.error, Object.fromEntries(f)), cors);
      if (!allow(ip)) return send(res, 429, form("That's a lot of messages. Try again in an hour."), cors);
      await db.query("INSERT INTO messages (name, email, message) VALUES ($1, $2, $3)", [v.value.name, v.value.email, v.value.message]);
      await mail(env, { subject: `New message from ${v.value.name}`, text: `${v.value.message}\n\n— ${v.value.name} <${v.value.email}>`, replyTo: v.value.email });
      return send(res, 200, page(`<h1>Thanks, ${esc(v.value.name)}</h1><p>Your message was sent. We'll reply to ${esc(v.value.email)}.</p>`), cors);
    }
    if (url.pathname === "/admin") {
      const key = url.searchParams.get("key") || "";
      if (!env.ADMIN_KEY) return send(res, 503, page("<h1>Set ADMIN_KEY first</h1>"));
      if (!same(key, env.ADMIN_KEY)) return send(res, 200, page(`<h1>Messages</h1><form><input type="password" name="key" placeholder="ADMIN_KEY" aria-label="Admin key"><button>Open</button></form>`));
      const { rows } = await db.query("SELECT at, name, email, message FROM messages ORDER BY id DESC LIMIT 200");
      return send(res, 200, page(`<h1>${rows.length} message${rows.length === 1 ? "" : "s"}</h1><table>${rows.map((r) => `<tr><td><b>${esc(r.name)}</b> &lt;<a href="mailto:${esc(r.email)}">${esc(r.email)}</a>&gt;<br><small>${new Date(r.at).toISOString().slice(0, 16).replace("T", " ")} UTC</small><p>${esc(r.message).replace(/\n/g, "<br>")}</p></td></tr>`).join("")}</table>`));
    }
    send(res, 404, page(`<h1>Not found</h1><p><a href="/">Contact form</a></p>`));
  };
}

if (process.argv[1] === import.meta.filename) {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.DATABASE_URL });
  await db.query(SCHEMA);
  if (!process.env.EMAIL_FROM || !process.env.NOTIFY_EMAIL) console.log("Messages are saved but not emailed: set EMAIL_FROM and NOTIFY_EMAIL to get them by email.");
  const handle = makeHandler(db, process.env);
  createServer((req, res) => handle(req, res).catch((e) => { console.error(e); res.writeHead(500).end("Something went wrong"); })).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
