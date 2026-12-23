// Gecko Pool Radar: watches new liquidity pools on a network (Base by default) through CoinGecko's
// GeckoTerminal data, keeps the ones that pass your filters, and posts them to Telegram or Discord.
// Each candidate is checked once more with CoinGecko's token data (paid per call over x402 from the CLI
// project's balance when "Paying for APIs" is on) before it's announced.
//
//   GET /             the radar: pools that passed, newest first, with a live chart for each
//   GET /api/pools    the same as JSON
// Variables: DATABASE_URL (CLI sets it), NETWORK (default base), MIN_LIQUIDITY_USD (default 20000),
// MIN_VOLUME_1H_USD (default 5000), MIN_BUYERS_1H (default 10), MAX_AGE_MINUTES (default 120),
// EVERY_MINUTES (default 2), TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID and/or DISCORD_WEBHOOK_URL,
// COINGECKO_API_KEY (optional).
//
// Not financial advice: new pools are often scams or rugs. This finds activity; it doesn't vouch for it.
import { createServer } from "node:http";
import { gecko, notify, usd, pct, compact } from "./gecko.js";
import { shell, stat, esc, cls, hhmm, short } from "./gecko-ui.js";

export const SCHEMA = "CREATE TABLE IF NOT EXISTS radar (address TEXT PRIMARY KEY, network TEXT NOT NULL, name TEXT NOT NULL, token TEXT, data JSONB NOT NULL, found_at TIMESTAMPTZ NOT NULL DEFAULT now())";

export function filters(env) {
  const n = (v, d) => (Number.isFinite(Number(v)) && v !== "" && v != null ? Number(v) : d);
  return { minLiquidity: n(env.MIN_LIQUIDITY_USD, 20_000), minVolume1h: n(env.MIN_VOLUME_1H_USD, 5_000), minBuyers1h: n(env.MIN_BUYERS_1H, 10), maxAgeMin: n(env.MAX_AGE_MINUTES, 120) };
}

/** Does a pool (GeckoTerminal's attributes) pass? Returns the reasons it doesn't, empty when it does. */
export function check(a, f, now = Date.now()) {
  const why = [];
  const age = (now - Date.parse(a.pool_created_at)) / 60_000;
  if (!(age <= f.maxAgeMin)) why.push(`older than ${f.maxAgeMin} min`);
  if (!(Number(a.reserve_in_usd) >= f.minLiquidity)) why.push("liquidity");
  if (!(Number(a.volume_usd?.h1) >= f.minVolume1h)) why.push("volume");
  if (!(Number(a.transactions?.h1?.buyers) >= f.minBuyers1h)) why.push("buyers");
  return why;
}

export function makeRadar(db, env, { g = gecko(env), send = (t) => notify(env, t) } = {}) {
  const network = env.NETWORK || "base";
  const f = filters(env);
  const state = { scanned: 0, lastScanAt: null, error: null };

  async function scan() {
    try {
      const res = await g.get(`onchain/networks/${network}/new_pools`, { page: 1, include: "base_token" });
      const pools = res?.data ?? [];
      const tokens = new Map((res?.included ?? []).filter((x) => x.type === "token").map((x) => [x.id, x.attributes]));
      state.scanned += pools.length;
      state.lastScanAt = Date.now();
      for (const p of pools) {
        const a = p.attributes;
        if (check(a, f).length) continue;
        const seen = await db.query("SELECT 1 FROM radar WHERE address = $1", [a.address]);
        if (seen.rows.length) continue;
        const base = tokens.get(p.relationships?.base_token?.data?.id) ?? {};
        const tokenAddress = base.address ?? p.relationships?.base_token?.data?.id?.split("_").pop();
        // One closer look at the token before announcing: market cap, total liquidity, top pools.
        let t = null;
        try { t = (await g.get(`onchain/networks/${network}/tokens/${tokenAddress}`))?.data?.attributes ?? null; } catch { /* announce without it */ }
        const row = {
          name: a.name, address: a.address, token: tokenAddress, symbol: t?.symbol ?? base.symbol ?? "",
          createdAt: a.pool_created_at, priceUsd: Number(a.base_token_price_usd), liquidity: Number(a.reserve_in_usd),
          volume1h: Number(a.volume_usd?.h1), buyers1h: Number(a.transactions?.h1?.buyers), sellers1h: Number(a.transactions?.h1?.sellers),
          change1h: Number(a.price_change_percentage?.h1), fdv: Number(t?.fdv_usd ?? a.fdv_usd), marketCap: t?.market_cap_usd == null ? null : Number(t.market_cap_usd),
          tokenLiquidity: t ? Number(t.total_reserve_in_usd) : null,
        };
        await db.query("INSERT INTO radar (address, network, name, token, data) VALUES ($1, $2, $3, $4, $5) ON CONFLICT DO NOTHING", [a.address, network, a.name, tokenAddress, JSON.stringify(row)]);
        await send(`New pool on ${network}: ${row.name}\nLiquidity ${compact(row.liquidity)} · 1h volume ${compact(row.volume1h)} · ${row.buyers1h} buyers · FDV ${compact(row.fdv)}\nhttps://www.geckoterminal.com/${network}/pools/${row.address}\nNot advice: new pools are often scams.`);
      }
      state.error = null;
    } catch (e) {
      state.error = e.message;
    }
    return state;
  }
  async function found(limit = 50) {
    return (await db.query("SELECT data, found_at FROM radar WHERE network = $1 ORDER BY found_at DESC LIMIT $2", [network, limit])).rows.map((r) => ({ ...(typeof r.data === "string" ? JSON.parse(r.data) : r.data), foundAt: r.found_at }));
  }
  return { scan, found, state, g, network, f };
}

export async function page(r) {
  const pools = await r.found(25);
  const s = r.state;
  const cards = pools.map((p, i) => `<section class="panel"><div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap"><h3>${esc(p.name)}</h3><span class="muted" style="font-size:13px">Found ${esc(new Date(p.foundAt).toISOString().slice(5, 16).replace("T", " "))} UTC · created ${esc(String(p.createdAt).slice(11, 16))} · <a href="https://www.geckoterminal.com/${esc(r.network)}/pools/${esc(p.address)}">GeckoTerminal</a></span></div>
<div class="stats">${stat("Price", usd(p.priceUsd))}${stat("1h", pct(p.change1h), cls(p.change1h))}${stat("Liquidity", compact(p.liquidity))}${stat("1h volume", compact(p.volume1h))}${stat("1h buyers / sellers", `${p.buyers1h} / ${p.sellers1h}`)}${stat("FDV", compact(p.fdv))}${p.marketCap ? stat("Market cap", compact(p.marketCap)) : ""}</div>
${i < 3 ? `<iframe title="Chart for ${esc(p.name)}" style="height:340px" loading="lazy" src="https://www.geckoterminal.com/${esc(r.network)}/pools/${esc(p.address)}?embed=1&info=0&swaps=0&grayscale=0&light_chart=0"></iframe>` : ""}</section>`).join("");
  const body = `<div class="stats">${stat("Min liquidity", compact(r.f.minLiquidity))}${stat("Min 1h volume", compact(r.f.minVolume1h))}${stat("Min 1h buyers", esc(r.f.minBuyers1h))}${stat("Max age", `${esc(r.f.maxAgeMin)} min`)}${stat("Pools scanned", esc(s.scanned))}</div>
<p class="warn">Not financial advice. New pools are often scams or rugs: this finds activity, it doesn't vouch for it.</p>
${s.error ? `<p class="warn">${esc(s.error)}</p>` : ""}
<h2>Passed the filters</h2>${cards || '<section class="panel"><p class="empty">Nothing has passed the filters yet. It checks every couple of minutes.</p></section>'}`;
  return shell({
    title: `Pool Radar · ${r.network}`, g: r.g, refresh: 120, body,
    sub: "New pools on GeckoTerminal that show real liquidity, volume and buyers in their first hour.",
    side: s.lastScanAt ? `Last scan ${esc(hhmm(s.lastScanAt))}` : "First scan running…",
    footer: `<a href="/api/pools">JSON</a>`,
  });
}

if (process.argv[1] === import.meta.filename) {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.DATABASE_URL });
  await db.query(SCHEMA);
  const r = makeRadar(db, process.env);
  const every = Math.max(Number(process.env.EVERY_MINUTES) || 2, 1);
  console.log(`Data: ${r.g.mode}`);
  const loop = async () => { await r.scan(); setTimeout(loop, every * 60_000); };
  loop();
  createServer(async (req, res) => {
    const path = new URL(req.url, "http://x").pathname;
    try {
      if (path === "/health") return res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ ok: true, ...r.state }));
      if (path === "/api/pools") return res.writeHead(200, { "content-type": "application/json", "access-control-allow-origin": "*" }).end(JSON.stringify({ pools: await r.found(100) }));
      if (path === "/") return res.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(await page(r));
      res.writeHead(404).end("Not found");
    } catch (e) { console.error(e); res.writeHead(500).end("Something went wrong"); }
  }).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
