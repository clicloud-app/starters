// Gecko Token Score: a paid API that turns CoinGecko's onchain token data into a health score from 0 to
// 100, with the reasons. Other apps and AI agents pay per call in USDC over x402 (CLI's paywall takes
// the payment before a request reaches this code), and this app pays CoinGecko for the data per call
// the same way. A data business with no accounts or API keys on either side.
//
//   GET /                                  free: what it sells, with example scores
//   GET /api/score/:network/:address       paid: the score for any token
// Variables: EXAMPLES (network:address pairs scored for the free page; default: CLI, AERO and VIRTUAL on
// Base), COINGECKO_API_KEY (optional; otherwise x402 via "Paying for APIs", or the free APIs).
//
// The score is a quick, transparent read of liquidity and trading, not financial advice or an audit.
import { createServer } from "node:http";
import { gecko, ledgerHtml, compact, pct, usd, ATTRIBUTION } from "./gecko.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
export const DEFAULT_EXAMPLES = "base:0x398BcB3B6140374F8abdf4b2e6599F2e5aE96174,base:0x940181a94A35A4569E4529A3CDfB74e38FD98631,base:0x0b3e328455c4059EEb9e3f84b5543F74E24e7E1b";

/**
 * Scores a token from CoinGecko's token data (with top_pools). Each check adds points and a plain reason.
 * Weights: liquidity depth 30, trading activity 25, pools and DEXes 15, recent trading 15, steadiness 10,
 * a verified market cap 5.
 */
export function score(token, pools, now = Date.now()) {
  const a = token.attributes;
  const reasons = [];
  let s = 0;
  const add = (pts, max, text) => { s += pts; reasons.push({ points: Math.round(pts), max, text }); };
  const fdv = Number(a.fdv_usd), mcap = a.market_cap_usd == null ? null : Number(a.market_cap_usd), liq = Number(a.total_reserve_in_usd), vol = Number(a.volume_usd?.h24);
  const base = mcap || fdv;

  const depth = base > 0 && liq > 0 ? liq / base : 0;
  add(depth >= 0.1 ? 30 : depth >= 0.05 ? 24 : depth >= 0.02 ? 15 : depth >= 0.005 ? 7 : 0, 30, `Liquidity is ${compact(liq)}, ${(depth * 100).toFixed(1)}% of its ${mcap ? "market cap" : "fully diluted value"}${depth < 0.02 ? ": thin, so large trades move the price a lot" : ""}.`);

  const turnover = liq > 0 ? vol / liq : 0;
  add(turnover >= 0.1 && turnover <= 5 ? 25 : turnover > 5 && turnover <= 20 ? 15 : turnover >= 0.02 ? 10 : turnover > 20 ? 5 : 0, 25, `24h volume is ${compact(vol)}, ${turnover.toFixed(2)}× its liquidity${turnover > 20 ? ": unusually high, which can mean wash trading" : turnover < 0.02 ? ": little trading" : ""}.`);

  const dexes = new Set(pools.map((p) => p.relationships?.dex?.data?.id).filter(Boolean));
  const deep = pools.filter((p) => Number(p.attributes?.reserve_in_usd) >= 50_000).length;
  add(Math.min(deep, 3) * 3 + Math.min(dexes.size, 2) * 3, 15, `${pools.length} top pool${pools.length === 1 ? "" : "s"} on ${dexes.size} DEX${dexes.size === 1 ? "" : "es"}, ${deep} with at least $50K.`);

  const last = Number(a.last_trade_timestamp) * 1000 || Math.max(0, ...pools.map((p) => Date.parse(p.attributes?.last_trade_timestamp) || Number(p.attributes?.last_trade_timestamp) * 1000 || 0));
  const hours = last ? (now - last) / 3_600_000 : Infinity;
  add(hours <= 1 ? 15 : hours <= 24 ? 10 : hours <= 168 ? 4 : 0, 15, last ? `Last trade ${hours < 1 ? "within the hour" : hours < 48 ? `${Math.round(hours)} hours ago` : `${Math.round(hours / 24)} days ago`}.` : "No recent trades found.");

  const top = pools[0]?.attributes;
  const ch = Math.abs(Number(top?.price_change_percentage?.h24));
  add(!Number.isFinite(ch) ? 5 : ch <= 15 ? 10 : ch <= 40 ? 6 : ch <= 80 ? 2 : 0, 10, Number.isFinite(ch) ? `Its main pool moved ${pct(Number(top.price_change_percentage.h24))} in 24h.` : "No 24h price change available.");

  add(mcap ? 5 : 0, 5, mcap ? "CoinGecko reports a verified market cap." : "No verified market cap on CoinGecko (only fully diluted value).");

  const value = Math.max(0, Math.min(100, Math.round(s)));
  return { score: value, grade: value >= 80 ? "A" : value >= 65 ? "B" : value >= 50 ? "C" : value >= 35 ? "D" : "E", reasons };
}

export function makeScorer(env, g = gecko(env)) {
  const cache = new Map();
  async function scoreToken(network, address) {
    if (!/^[a-z0-9_-]{2,40}$/.test(network) || !/^[A-Za-z0-9]{20,64}$/.test(address)) throw Object.assign(new Error("Use /api/score/<network>/<token address>, e.g. /api/score/base/0x…"), { status: 400 });
    const key = `${network}:${address.toLowerCase()}`;
    const hit = cache.get(key);
    if (hit && Date.now() - hit.at < 60_000) return hit.value;
    const res = await g.get(`onchain/networks/${network}/tokens/${address}`, { include: "top_pools" }).catch((e) => { throw Object.assign(e, { status: e.status === 404 ? 404 : 502 }); });
    const t = res?.data;
    if (!t) throw Object.assign(new Error("CoinGecko doesn't know that token."), { status: 404 });
    const pools = (res.included ?? []).filter((x) => x.type === "pool").sort((x, y) => Number(y.attributes.reserve_in_usd) - Number(x.attributes.reserve_in_usd));
    const value = {
      network, address: t.attributes.address, name: t.attributes.name, symbol: t.attributes.symbol, priceUsd: Number(t.attributes.price_usd),
      ...score(t, pools), checkedAt: new Date().toISOString(), source: "CoinGecko onchain data (GeckoTerminal)", note: "A quick read of liquidity and trading, not financial advice or an audit.",
    };
    cache.set(key, { at: Date.now(), value });
    return value;
  }
  return { scoreToken, g };
}

const CSS = `body{margin:0;font:15px/1.55 system-ui,sans-serif;background:#faf8f3;color:#1b1a17}main{max-width:860px;margin:0 auto;padding:32px 20px 48px}h1{margin:0;font-size:1.7rem}.muted{color:#6a665c}code{background:#efece3;padding:2px 6px;border-radius:5px;font-size:13px}pre{background:#1b1a17;color:#f3f0e6;padding:14px;border-radius:10px;overflow:auto;font-size:13px}.card{background:#fff;border:1px solid #e7e3d7;border-radius:12px;padding:16px 18px;margin:12px 0}.top{display:flex;align-items:center;gap:16px}.badge{width:64px;height:64px;border-radius:14px;display:grid;place-items:center;font-size:1.6rem;font-weight:800;color:#fff}.A{background:#11703a}.B{background:#4d7c0f}.C{background:#a16207}.D{background:#c2410c}.E{background:#b91c1c}ul{margin:8px 0 0;padding-left:18px}li{margin:3px 0}.pts{color:#6a665c;font-variant-numeric:tabular-nums}a{color:#2459c9}footer{margin-top:28px;font-size:13px;color:#6a665c}`;

export function page(s, examples) {
  const cards = examples.map((x) => x.error ? `<div class="card muted">${esc(x.id)}: ${esc(x.error)}</div>` : `<div class="card"><div class="top"><div class="badge ${x.grade}">${x.score}</div><div><b>${esc(x.name)} (${esc(x.symbol)})</b><br><span class="muted">${esc(x.network)} · ${usd(x.priceUsd)} · grade ${x.grade}</span></div></div><ul>${x.reasons.map((r) => `<li>${esc(r.text)} <span class="pts">${r.points}/${r.max}</span></li>`).join("")}</ul></div>`).join("");
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Token Score API</title><style>${CSS}</style></head><body><main>
<h1>Token Score API</h1><p class="muted">A health score from 0 to 100 for any token CoinGecko tracks onchain, with the reasons: liquidity depth, trading, pools, recent activity and steadiness. Paid per call in USDC over x402, by people or AI agents, with no account or API key.</p>
<pre>GET /api/score/base/0x940181a94A35A4569E4529A3CDfB74e38FD98631
→ 402 Payment Required (the price is in the response)
→ pay with any x402 client, call again
→ {"score": 87, "grade": "A", "reasons": [...]}</pre>
<h2 style="font-size:1.05rem">Examples</h2>${cards}
<details class="card"><summary>What the data cost this app</summary>${ledgerHtml(s.g, esc)}</details>
<footer>A quick read of liquidity and trading, not financial advice or an audit. ${ATTRIBUTION}.</footer></main></body></html>`;
}

if (process.argv[1] === import.meta.filename) {
  const s = makeScorer(process.env);
  console.log(`Data: ${s.g.mode}`);
  let examples = [], examplesAt = 0;
  const refreshExamples = async () => {
    const list = String(process.env.EXAMPLES || DEFAULT_EXAMPLES).split(",").map((x) => x.trim()).filter(Boolean).slice(0, 5);
    examples = await Promise.all(list.map(async (id) => { const [n, a] = id.split(":"); try { return await s.scoreToken(n, a); } catch (e) { return { id, error: e.message }; } }));
    examplesAt = Date.now();
  };
  createServer(async (req, res) => {
    const path = new URL(req.url, "http://x").pathname;
    const json = (st, b) => res.writeHead(st, { "content-type": "application/json" }).end(JSON.stringify(b));
    try {
      if (path === "/health") return json(200, { ok: true });
      const m = path.match(/^\/api\/score\/([^/]+)\/([^/]+)$/);
      if (m) return json(200, await s.scoreToken(m[1], m[2]));
      if (path === "/") {
        if (Date.now() - examplesAt > 3_600_000) await refreshExamples();
        return res.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(page(s, examples));
      }
      json(404, { error: "Not found. Try /api/score/base/<token address>." });
    } catch (e) {
      json(e.status ?? 500, { error: e.message });
    }
  }).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
