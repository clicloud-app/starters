// Gecko Market Brief: a short daily crypto market brief, written by an AI model from live CoinGecko data
// and posted to Telegram or Discord. Every brief is kept on a public archive page.
// Without an AI model it posts a plain data brief instead.
//
//   GET /                      the latest brief and the archive
//   POST /brief?key=ADMIN_KEY  write one now
// Variables: DATABASE_URL (CLI sets it), ADMIN_KEY, COINS (CoinGecko ids, default bitcoin,ethereum,solana),
// NETWORK (trending pools from, default base), BRIEF_HOUR_UTC (default 13), AUDIENCE (who it's for),
// TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID and/or DISCORD_WEBHOOK_URL, OPENAI_BASE_URL / OPENAI_API_KEY /
// AI_MODEL (CLI's AI models or your own, any OpenAI-compatible API), COINGECKO_API_KEY (optional).
import { createServer } from "node:http";
import { timingSafeEqual } from "node:crypto";
import { gecko, notify, ledgerHtml, usd, pct, compact, ATTRIBUTION } from "./gecko.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const same = (a, b) => !!a && !!b && a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));
export const SCHEMA = "CREATE TABLE IF NOT EXISTS briefs (id BIGSERIAL PRIMARY KEY, day DATE NOT NULL UNIQUE, text TEXT NOT NULL, by_ai BOOLEAN NOT NULL, data JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())";

/** The day's numbers: coins with price, 24h change and market cap, and the top trending pools. */
export async function gather(g, env) {
  const coins = String(env.COINS || "bitcoin,ethereum,solana").split(",").map((s) => s.trim()).filter(Boolean).slice(0, 20);
  const network = env.NETWORK || "base";
  const p = await g.get("simple/price", { ids: coins.join(","), vs_currencies: "usd", include_24hr_change: true, include_market_cap: true });
  const tr = await g.get(`onchain/networks/${network}/trending_pools`, { page: 1 });
  return {
    date: new Date().toISOString().slice(0, 10), network,
    coins: coins.filter((id) => p[id]).map((id) => ({ id, usd: p[id].usd, change24h: p[id].usd_24h_change, marketCap: p[id].usd_market_cap })),
    trending: (tr?.data ?? []).slice(0, 5).map((x) => ({ name: x.attributes.name, change24h: Number(x.attributes.price_change_percentage?.h24), volume24h: Number(x.attributes.volume_usd?.h24), liquidity: Number(x.attributes.reserve_in_usd) })),
  };
}

/** A plain brief from the numbers alone. */
export function plainBrief(d) {
  const lines = [`Market brief, ${d.date}`, ""];
  for (const c of d.coins) lines.push(`${c.id}: ${usd(c.usd)} (${pct(c.change24h)} 24h)`);
  if (d.trending.length) { lines.push("", `Trending on ${d.network}:`); for (const t of d.trending) lines.push(`${t.name}: ${pct(t.change24h)} 24h, ${compact(t.volume24h)} volume`); }
  lines.push("", "Data: CoinGecko. Not financial advice.");
  return lines.join("\n");
}

/** Asks an OpenAI-compatible model; drops optional settings a provider refuses (Anthropic's refuses temperature on some models). */
export async function aiBrief(env, d, fetchFn = fetch) {
  if (!env.OPENAI_API_KEY) return null;
  const base = (env.OPENAI_BASE_URL || "https://api.openai.com/v1").replace(/\/$/, "");
  const opt = { temperature: 0.4 };
  const messages = [
    { role: "system", content: `You write a short daily crypto market brief for ${env.AUDIENCE || "busy people who follow crypto"}. 120 to 180 words, plain text, no markdown headings, at most 5 short paragraphs or lines. Use only the numbers given; don't invent news or reasons you weren't given. Be neutral: no predictions, no advice to buy or sell. End with: "Data: CoinGecko. Not financial advice."` },
    { role: "user", content: JSON.stringify(d) },
  ];
  for (;;) {
    const r = await fetchFn(`${base}/chat/completions`, { method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${env.OPENAI_API_KEY}` }, body: JSON.stringify({ model: env.AI_MODEL || "gpt-4o-mini", max_tokens: 500, ...opt, messages }), signal: AbortSignal.timeout(60_000) });
    const j = await r.json().catch(() => ({}));
    const msg = j?.error?.message ?? "";
    const refused = r.status === 400 && Object.keys(opt).find((k) => msg.includes(k));
    if (refused) { delete opt[refused]; continue; }
    if (!r.ok) throw new Error(msg || `The model answered ${r.status}`);
    return String(j.choices?.[0]?.message?.content ?? "").trim() || null;
  }
}

export function makeBrief(db, env, { g = gecko(env), send = (t) => notify(env, t), fetchFn = fetch } = {}) {
  const state = { lastError: null };
  async function write(force = false) {
    const day = new Date().toISOString().slice(0, 10);
    if (!force && (await db.query("SELECT 1 FROM briefs WHERE day = $1", [day])).rows.length) return null;
    const d = await gather(g, env);
    let text = null, byAi = false;
    try { text = await aiBrief(env, d, fetchFn); byAi = !!text; } catch (e) { state.lastError = `AI: ${e.message}`; }
    text ||= plainBrief(d);
    await db.query("INSERT INTO briefs (day, text, by_ai, data) VALUES ($1, $2, $3, $4) ON CONFLICT (day) DO UPDATE SET text = EXCLUDED.text, by_ai = EXCLUDED.by_ai, data = EXCLUDED.data, created_at = now()", [day, text, byAi, JSON.stringify(d)]);
    await send(text);
    return { day, text, byAi };
  }
  async function tick(now = new Date()) {
    try { if (now.getUTCHours() >= (Number(env.BRIEF_HOUR_UTC) || 13)) await write(); } catch (e) { state.lastError = e.message; }
  }
  return { write, tick, state, g };
}

const CSS = `body{margin:0;font:17px/1.65 Georgia,'Iowan Old Style',serif;background:#fbfaf6;color:#1f1d18}main{max-width:700px;margin:0 auto;padding:40px 22px 60px}h1{font:700 1.6rem system-ui,sans-serif;margin:0}.muted{color:#6d685c;font:14px system-ui,sans-serif}.brief{white-space:pre-wrap;background:#fff;border:1px solid #e8e3d6;border-radius:12px;padding:20px 22px;margin:18px 0}h2{font:600 1rem system-ui,sans-serif;margin:28px 0 8px}details{font:14px system-ui,sans-serif;margin:6px 0}summary{cursor:pointer}a{color:#1f4fd1}table{width:100%;border-collapse:collapse}td,th{padding:5px;border-bottom:1px solid #eee;text-align:left}.n{text-align:right}footer{margin-top:30px}`;

export async function page(b, env) {
  const rows = (await b.db.query("SELECT day, text, by_ai FROM briefs ORDER BY day DESC LIMIT 30")).rows;
  const [latest, ...older] = rows;
  const day = (d) => new Date(d).toISOString().slice(0, 10);
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Market Brief</title><style>${CSS}</style></head><body><main>
<h1>Market Brief</h1><p class="muted">A short daily brief from live CoinGecko data${env.OPENAI_API_KEY ? ", written by an AI model" : ""}. New every day at ${Number(env.BRIEF_HOUR_UTC) || 13}:00 UTC.${b.state.lastError ? ` Last problem: ${esc(b.state.lastError)}` : ""}</p>
${latest ? `<p class="muted">${esc(day(latest.day))}${latest.by_ai ? " · written by AI from the data" : " · data only"}</p><div class="brief">${esc(latest.text)}</div>` : '<div class="brief muted">The first brief arrives at the next brief hour.</div>'}
${older.length ? `<h2>Earlier</h2>${older.map((r) => `<details><summary>${esc(day(r.day))}</summary><div class="brief">${esc(r.text)}</div></details>`).join("")}` : ""}
<details><summary>What the data cost</summary>${ledgerHtml(b.g, esc)}</details>
<footer class="muted">${ATTRIBUTION}. Not financial advice.</footer></main></body></html>`;
}

if (process.argv[1] === import.meta.filename) {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.DATABASE_URL });
  await db.query(SCHEMA);
  const b = makeBrief(db, process.env);
  b.db = db;
  console.log(`Data: ${b.g.mode}${process.env.OPENAI_API_KEY ? ", AI on" : ", no AI model: data-only briefs"}`);
  const loop = async () => { await b.tick(); setTimeout(loop, 5 * 60_000); };
  loop();
  createServer(async (req, res) => {
    const url = new URL(req.url, "http://x");
    try {
      if (url.pathname === "/health") return res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ ok: true, lastError: b.state.lastError }));
      if (url.pathname === "/brief" && req.method === "POST") {
        if (!same(url.searchParams.get("key") || "", process.env.ADMIN_KEY || "")) return res.writeHead(401).end("Add ?key=ADMIN_KEY");
        const r = await b.write(true);
        return res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify(r));
      }
      if (url.pathname === "/") return res.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(await page(b, process.env));
      res.writeHead(404).end("Not found");
    } catch (e) { console.error(e); res.writeHead(500).end(e.message); }
  }).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
