// USDC checkout on Base: make a payment link for any amount, share it, and see it marked paid when the
// USDC arrives in your wallet. Payments go straight from the payer's wallet to RECEIVE_ADDRESS; this app
// only watches Base, so it holds no keys and can't move funds.
//
// How it matches payments: each payment link asks for a unique amount (your price plus under one cent,
// e.g. 25.004817 USDC), so a transfer of exactly that amount to your address settles that link.
//   /admin                       make links and see payments (ADMIN_KEY)
//   POST /api/invoices           {"amount": "25.00", "memo": "Order 1042"} with Authorization: Bearer <API_KEY>
//   GET  /api/invoices/:id       status of one link (public)
//   /pay/:id                     the page you share
// When a link is paid it can POST to WEBHOOK_URL, signed with WEBHOOK_SECRET (x-signature: sha256 HMAC
// of the body, hex).
// Variables: DATABASE_URL (CLI sets it), RECEIVE_ADDRESS (your wallet), ADMIN_KEY, API_KEY, WEBHOOK_URL,
// WEBHOOK_SECRET, SHOP_NAME, EXPIRES_MINUTES (default 60), RPC_URL (recommended), NETWORK.
import { createServer } from "node:http";
import { createHmac, randomBytes, randomInt, timingSafeEqual } from "node:crypto";
import { formatUnits, parseAbiItem, parseUnits } from "viem";
import { chainId, client, explorer, isAddress, logsInChunks, network, NETWORKS } from "./chain.js";

const TRANSFER = parseAbiItem("event Transfer(address indexed from, address indexed to, uint256 value)");
export const SCHEMA = [
  "CREATE TABLE IF NOT EXISTS invoices (id TEXT PRIMARY KEY, units BIGINT NOT NULL, memo TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open', created_at TIMESTAMPTZ NOT NULL DEFAULT now(), expires_at TIMESTAMPTZ NOT NULL, paid_tx TEXT, paid_from TEXT, paid_at TIMESTAMPTZ)",
  "CREATE UNIQUE INDEX IF NOT EXISTS invoices_open_units ON invoices (units) WHERE status = 'open'",
  "CREATE UNIQUE INDEX IF NOT EXISTS invoices_paid_tx ON invoices (paid_tx) WHERE paid_tx IS NOT NULL",
  "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const same = (a, b) => !!a && !!b && a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));
export const usd = (units) => formatUnits(BigInt(units), 6);

/** The amount to ask for: the price in whole cents plus a random 1–9,999 micro-USDC, so each open link is unique. */
export function uniqueUnits(amount, rand = () => randomInt(1, 10_000)) {
  if (!/^\d{1,7}(\.\d{1,2})?$/.test(String(amount).trim())) throw Object.assign(new Error("amount must be dollars, like 25 or 25.00 (up to 9,999,999.99)."), { status: 400 });
  const base = parseUnits(String(amount).trim(), 6);
  if (base <= 0n) throw Object.assign(new Error("amount must be more than 0."), { status: 400 });
  return base + BigInt(rand());
}

export class Checkout {
  constructor(db, env, c = client(env)) { this.db = db; this.env = env; this.c = c; this.lastError = null; }
  async create(amount, memo = "") {
    const minutes = Math.min(Math.max(Number(this.env.EXPIRES_MINUTES) || 60, 5), 10_080);
    for (let i = 0; i < 8; i++) {
      const id = randomBytes(6).toString("base64url");
      const units = uniqueUnits(amount);
      const r = await this.db.query(`INSERT INTO invoices (id, units, memo, expires_at) VALUES ($1, $2, $3, now() + interval '${minutes} minutes') ON CONFLICT DO NOTHING RETURNING *`, [id, units.toString(), String(memo).slice(0, 200)]);
      if (r.rows.length) return r.rows[0];
    }
    throw new Error("Couldn't pick a unique amount; try again.");
  }
  async get(id) { return (await this.db.query("SELECT * FROM invoices WHERE id = $1", [id])).rows[0] ?? null; }
  async meta(key) { return (await this.db.query("SELECT value FROM meta WHERE key = $1", [key])).rows[0]?.value ?? null; }
  async setMeta(key, value) { await this.db.query("INSERT INTO meta (key, value) VALUES ($1, $2) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", [key, String(value)]); }
  /** Settles the open link asking for exactly this amount, if any. Returns the paid invoice or null. */
  async settle(log) {
    const r = await this.db.query("UPDATE invoices SET status = 'paid', paid_tx = $2, paid_from = $3, paid_at = now() WHERE status = 'open' AND units = $1 AND expires_at > now() - interval '10 minutes' AND NOT EXISTS (SELECT 1 FROM invoices WHERE paid_tx = $2) RETURNING *", [log.args.value.toString(), log.transactionHash, log.args.from.toLowerCase()]);
    return r.rows[0] ?? null;
  }
  async notify(inv) {
    if (!this.env.WEBHOOK_URL) return;
    const body = JSON.stringify({ event: "invoice.paid", id: inv.id, amount: usd(inv.units), memo: inv.memo, tx: inv.paid_tx, from: inv.paid_from, paidAt: inv.paid_at });
    const sig = createHmac("sha256", this.env.WEBHOOK_SECRET || "").update(body).digest("hex");
    await fetch(this.env.WEBHOOK_URL, { method: "POST", headers: { "content-type": "application/json", "x-signature": sig }, body, signal: AbortSignal.timeout(10_000) }).catch((e) => console.error("webhook failed", String(e)));
  }
  async step() {
    await this.db.query("UPDATE invoices SET status = 'expired' WHERE status = 'open' AND expires_at < now() - interval '10 minutes'");
    const latest = (await this.c.getBlockNumber()) - 1n;
    const saved = await this.meta("scanned_to");
    const from = saved === null ? latest - 200n : BigInt(saved) + 1n;
    if (from > latest) return [];
    const to = from + 5_000n > latest ? latest : from + 4_999n;
    const usdc = NETWORKS[network(this.env)].usdc;
    const logs = await logsInChunks(this.c, { address: usdc, event: TRANSFER, args: { to: this.env.RECEIVE_ADDRESS }, fromBlock: from, toBlock: to, chunk: 1000n });
    const paid = [];
    for (const l of logs) { const inv = await this.settle(l); if (inv) { paid.push(inv); await this.notify(inv); } }
    await this.setMeta("scanned_to", to);
    return paid;
  }
  async run() {
    for (;;) {
      try { await this.step(); this.lastError = null; } catch (e) { this.lastError = String(e.shortMessage || e.message || e); console.error(this.lastError); }
      await new Promise((r) => setTimeout(r, 4000));
    }
  }
}

const shell = (title, inner) => `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${esc(title)}</title>
<style>body{margin:0;min-height:100vh;font:16px/1.55 system-ui,sans-serif;background:#eef2f9;color:#0c1426}main{max-width:520px;margin:0 auto;padding:40px 20px}.card{background:#fff;border-radius:16px;padding:22px;box-shadow:0 1px 2px #0c142614}h1{margin:0 0 4px;font-size:1.5rem}.amt{font-size:2.2rem;font-weight:800;margin:10px 0 2px;font-variant-numeric:tabular-nums}.muted{color:#5b6680;font-size:14px}code{display:block;word-break:break-all;background:#eef2f9;padding:10px;border-radius:8px;margin:6px 0;font-size:14px}button,.btn{display:inline-block;padding:13px 18px;border:0;border-radius:12px;background:#0052ff;color:#fff;font:inherit;font-weight:700;cursor:pointer;text-decoration:none}button.ghost{background:#eef2f9;color:#0c1426;padding:8px 12px;font-weight:600;font-size:14px}.paid{color:#0a7a3e;font-weight:700}.err{color:#a3240b}table{width:100%;border-collapse:collapse;margin-top:14px}td{padding:8px 4px;border-bottom:1px solid #e3e8f2;font-size:14px}input{padding:11px;border:1px solid #cdd5e4;border-radius:10px;font:inherit}form{display:flex;gap:8px;flex-wrap:wrap}a{color:#0047d9}</style></head><body><main>${inner}</main></body></html>`;

export function payPage(env, inv) {
  const net = network(env);
  const amount = usd(inv.units);
  const status = inv.status === "paid" ? `<p class="paid">Paid ✓ <a href="${explorer(env)}/tx/${esc(inv.paid_tx)}">transaction</a></p>` : inv.status === "expired" ? `<p class="err">This link has expired. Ask for a new one.</p>` : `<p id="st" class="muted" aria-live="polite">Waiting for payment…</p>`;
  return shell(`Pay ${amount} USDC`, `<div class="card"><h1>${esc(env.SHOP_NAME || "Payment")}</h1>${inv.memo ? `<p class="muted">${esc(inv.memo)}</p>` : ""}<div class="amt">${esc(amount)} USDC</div><p class="muted">on ${net === "base" ? "Base" : "Base Sepolia"} · send exactly this amount, including the last digits</p>
${inv.status === "open" ? `<p style="margin-top:18px"><button id="pay">Pay with wallet</button></p><p class="muted">Or send it from any wallet or exchange that sends the exact amount, to:</p><code>${esc(env.RECEIVE_ADDRESS)}</code><button class="ghost" id="copy">Copy address</button> <button class="ghost" id="copyAmt">Copy amount</button>` : ""}
${status}</div>
<script>
const C=${JSON.stringify({ id: inv.id, status: inv.status, usdc: NETWORKS[net].usdc, to: env.RECEIVE_ADDRESS, units: String(inv.units), chainId: "0x" + chainId(env).toString(16), amount })};
const $=id=>document.getElementById(id),st=$('st');
const word=h=>h.replace(/^0x/,'').toLowerCase().padStart(64,'0');
if($('copy'))$('copy').onclick=()=>navigator.clipboard.writeText(C.to);
if($('copyAmt'))$('copyAmt').onclick=()=>navigator.clipboard.writeText(C.amount);
if($('pay'))$('pay').onclick=async()=>{const eth=window.ethereum;if(!eth){st.textContent='No wallet in this browser: send the exact amount to the address below from any wallet.';return;}
try{const [from]=await eth.request({method:'eth_requestAccounts'});await eth.request({method:'wallet_switchEthereumChain',params:[{chainId:C.chainId}]});
const data='0xa9059cbb'+word(C.to)+word(BigInt(C.units).toString(16));
await eth.request({method:'eth_sendTransaction',params:[{from,to:C.usdc,data}]});st.textContent='Sent. Waiting for Base to confirm it…';}
catch(e){st.className='err';st.textContent=e&&e.code===4001?'You cancelled in your wallet.':'Your wallet couldn\\'t send it. You can also send the exact amount by hand.';}};
if(C.status==='open')setInterval(async()=>{try{const r=await (await fetch('/api/invoices/'+C.id)).json();if(r.status!=='open')location.reload();}catch{}},5000);
</script>`);
}

export function makeHandler(checkout, env) {
  const readJson = (req) => new Promise((ok) => { let b = ""; req.on("data", (c) => { b += c; if (b.length > 10_000) req.destroy(); }); req.on("end", () => { try { ok(JSON.parse(b || "{}")); } catch { ok(null); } }); });
  const readForm = (req) => new Promise((ok) => { let b = ""; req.on("data", (c) => { b += c; if (b.length > 10_000) req.destroy(); }); req.on("end", () => ok(new URLSearchParams(b))); });
  const pub = (inv, origin) => ({ id: inv.id, amount: usd(inv.units), memo: inv.memo, status: inv.status, url: `${origin}/pay/${inv.id}`, address: env.RECEIVE_ADDRESS, network: network(env), expiresAt: inv.expires_at, tx: inv.paid_tx ?? null, paidAt: inv.paid_at ?? null });
  return async (req, res) => {
    const url = new URL(req.url, "http://x");
    const origin = `https://${req.headers["x-forwarded-host"] || req.headers.host}`;
    const json = (status, body) => res.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify(body));
    const html = (status, body) => res.writeHead(status, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" }).end(body);
    try {
      if (url.pathname === "/health") return json(200, { ok: true, lastError: checkout.lastError });
      if (!isAddress(env.RECEIVE_ADDRESS)) return html(503, shell("Setup", `<h1>Set RECEIVE_ADDRESS</h1><p>Put the Base wallet that should receive USDC in the RECEIVE_ADDRESS variable.</p>`));
      const pay = url.pathname.match(/^\/pay\/([\w-]{4,20})$/);
      if (pay) { const inv = await checkout.get(pay[1]); return inv ? html(200, payPage(env, inv)) : html(404, shell("Not found", "<h1>No such payment link</h1>")); }
      const one = url.pathname.match(/^\/api\/invoices\/([\w-]{4,20})$/);
      if (one && req.method === "GET") { const inv = await checkout.get(one[1]); return inv ? json(200, pub(inv, origin)) : json(404, { error: "No such invoice." }); }
      if (url.pathname === "/api/invoices" && req.method === "POST") {
        if (!same((req.headers.authorization || "").replace(/^Bearer\s+/i, ""), env.API_KEY)) return json(401, { error: "Send Authorization: Bearer <API_KEY>." });
        const b = await readJson(req);
        if (!b) return json(400, { error: "Send JSON." });
        return json(201, pub(await checkout.create(b.amount, b.memo), origin));
      }
      if (url.pathname === "/admin") {
        const form = req.method === "POST" ? await readForm(req) : null;
        const key = form ? form.get("key") : url.searchParams.get("key");
        if (!env.ADMIN_KEY) return html(503, shell("Setup", "<h1>Set ADMIN_KEY first</h1>"));
        if (!same(key || "", env.ADMIN_KEY)) return html(200, shell("Payments", `<h1>Payments</h1><form method="post"><input type="password" name="key" placeholder="ADMIN_KEY" aria-label="Admin key"><button>Open</button></form>`));
        let made = "";
        if (form?.get("amount")) { const inv = await checkout.create(form.get("amount"), form.get("memo") || ""); made = `<p>New link: <a href="/pay/${inv.id}">${origin}/pay/${inv.id}</a> for ${usd(inv.units)} USDC</p>`; }
        const { rows } = await checkout.db.query("SELECT * FROM invoices ORDER BY created_at DESC LIMIT 100");
        return html(200, shell("Payments", `<h1>Payments</h1><p class="muted">Paid into ${esc(env.RECEIVE_ADDRESS)}</p>${made}<form method="post"><input type="hidden" name="key" value="${esc(key)}"><input name="amount" placeholder="25.00" required aria-label="Amount in dollars" size="8"><input name="memo" placeholder="What it's for" aria-label="Memo"><button>Make link</button></form>
<table>${rows.map((r) => `<tr><td><a href="/pay/${r.id}">${esc(usd(r.units))}</a></td><td>${esc(r.memo)}</td><td class="${r.status === "paid" ? "paid" : "muted"}">${r.status}</td><td class="muted">${new Date(r.created_at).toISOString().slice(0, 16).replace("T", " ")}</td></tr>`).join("")}</table>`));
      }
      if (url.pathname === "/") return html(200, shell(env.SHOP_NAME || "Checkout", `<h1>${esc(env.SHOP_NAME || "Checkout")}</h1><p>USDC payments on Base. The owner makes payment links at <a href="/admin">/admin</a>.</p>`));
      json(404, { error: "Not found" });
    } catch (e) {
      if (e.status) return json(e.status, { error: e.message });
      console.error(e);
      json(500, { error: "Something went wrong." });
    }
  };
}

if (process.argv[1] === import.meta.filename) {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.DATABASE_URL });
  for (const s of SCHEMA) await db.query(s);
  const checkout = new Checkout(db, process.env);
  createServer(makeHandler(checkout, process.env)).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
  if (isAddress(process.env.RECEIVE_ADDRESS)) checkout.run();
  else console.log("Set RECEIVE_ADDRESS to start watching for payments.");
}
