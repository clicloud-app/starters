// Gecko Token Hub: a home page for a token, live from CoinGecko. Price, market cap, liquidity, volume,
// its pools and a live chart, plus your project's own description and links, on your own domain.
// For token teams who want one page to send people to.
//
//   GET /            the token page
//   GET /api/token   the same data as JSON
// Variables: TOKEN_ADDRESS, NETWORK (GeckoTerminal network id, default base), ABOUT (a paragraph about the
// project), LINKS ("Label|https://url" pairs separated by ;), ACCENT (a CSS colour), BUY_URL (where to
// buy, optional), COINGECKO_API_KEY (optional; otherwise x402 via "Paying for APIs", or the free APIs).
import { createServer } from "node:http";
import { gecko, ledgerHtml, usd, pct, compact, ATTRIBUTION } from "./gecko.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const safeUrl = (u) => (/^https:\/\/[^\s"'<>]+$/.test(u || "") ? u : null);

export function parseLinks(raw) {
  return String(raw || "").split(";").map((p) => p.split("|").map((s) => s.trim())).filter(([l, u]) => l && safeUrl(u)).slice(0, 12).map(([label, url]) => ({ label, url }));
}

export function makeHub(env, g = gecko(env)) {
  const network = env.NETWORK || "base";
  const address = env.TOKEN_ADDRESS || "";
  let cache = null, at = 0;
  async function load() {
    if (cache && Date.now() - at < 60_000) return cache;
    if (!/^[A-Za-z0-9]{20,64}$/.test(address)) throw new Error("Set TOKEN_ADDRESS to your token's contract address.");
    const res = await g.get(`onchain/networks/${network}/tokens/${address}`, { include: "top_pools" });
    const t = res.data.attributes;
    const pools = (res.included ?? []).filter((x) => x.type === "pool").map((p) => ({
      name: p.attributes.name, address: p.attributes.address, dex: p.relationships?.dex?.data?.id ?? "", liquidity: Number(p.attributes.reserve_in_usd),
      volume24h: Number(p.attributes.volume_usd?.h24), change24h: Number(p.attributes.price_change_percentage?.h24),
    })).sort((a, b) => b.liquidity - a.liquidity);
    cache = {
      name: t.name, symbol: t.symbol, address: t.address, network, image: safeUrl(t.image_url), coingeckoId: t.coingecko_coin_id || null,
      priceUsd: Number(t.price_usd), change24h: pools[0]?.change24h ?? null, fdv: Number(t.fdv_usd), marketCap: t.market_cap_usd == null ? null : Number(t.market_cap_usd),
      liquidity: Number(t.total_reserve_in_usd), volume24h: Number(t.volume_usd?.h24), supply: Number(t.normalized_total_supply ?? NaN), pools, updatedAt: new Date().toISOString(),
    };
    at = Date.now();
    return cache;
  }
  return { load, g, network, address };
}

export function page(h, t, env) {
  const accent = /^(#[0-9a-f]{3,8}|[a-z]+)$/i.test(env.ACCENT || "") ? env.ACCENT : "#3b5bdb";
  const links = parseLinks(env.LINKS);
  const cg = t.coingeckoId ? `https://www.coingecko.com/en/coins/${encodeURIComponent(t.coingeckoId)}` : null;
  const buy = safeUrl(env.BUY_URL);
  const stat = (k, v, extra = "") => `<div class="stat"><div class="k">${k}</div><div class="v ${extra}">${v}</div></div>`;
  const chartPool = t.pools[0];
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${esc(t.name)} (${esc(t.symbol)})</title>
<meta name="description" content="${esc((env.ABOUT || `${t.name} on ${t.network}`).slice(0, 160))}"><meta property="og:title" content="${esc(t.name)} (${esc(t.symbol)})">${t.image ? `<meta property="og:image" content="${esc(t.image)}">` : ""}
<style>body{margin:0;font:16px/1.55 system-ui,sans-serif;background:#f5f6fa;color:#11141c}main{max-width:980px;margin:0 auto;padding:34px 20px 56px}.head{display:flex;align-items:center;gap:16px}.head img{width:56px;height:56px;border-radius:50%}h1{margin:0;font-size:1.8rem}.price{font-size:2.4rem;font-weight:800;font-variant-numeric:tabular-nums;margin:14px 0 0}.up{color:#11703a}.down{color:#b3261e}.muted{color:#5b6274}.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:20px 0}.stat{background:#fff;border:1px solid #e2e5ee;border-radius:12px;padding:12px 14px}.k{font-size:12px;color:#5b6274}.v{font-weight:700;font-variant-numeric:tabular-nums}iframe{width:100%;height:460px;border:0;border-radius:12px;background:#fff}.links{display:flex;flex-wrap:wrap;gap:8px;margin:16px 0}.links a{padding:8px 14px;border-radius:99px;border:1.5px solid ${accent};color:${accent};text-decoration:none;font-weight:600;font-size:14px}.links a.buy{background:${accent};color:#fff}.card{background:#fff;border:1px solid #e2e5ee;border-radius:12px;padding:14px 16px;margin:16px 0}table{width:100%;border-collapse:collapse}td,th{padding:7px 6px;border-bottom:1px solid #eef0f5;text-align:left}th{font-size:12px;color:#5b6274}.n{text-align:right;font-variant-numeric:tabular-nums}code{font-size:12px}a{color:${accent}}footer{margin-top:28px;font-size:13px;color:#5b6274}</style></head><body><main>
<div class="head">${t.image ? `<img src="${esc(t.image)}" alt="">` : ""}<div><h1>${esc(t.name)} <span class="muted">${esc(t.symbol)}</span></h1><div class="muted">on ${esc(t.network)} · <code>${esc(t.address)}</code></div></div></div>
<div class="price">${usd(t.priceUsd)} <span class="${Number(t.change24h) >= 0 ? "up" : "down"}" style="font-size:1.1rem">${pct(t.change24h)} 24h</span></div>
${env.ABOUT ? `<p>${esc(env.ABOUT)}</p>` : ""}
<div class="links">${buy ? `<a class="buy" href="${esc(buy)}" rel="noopener">Buy ${esc(t.symbol)}</a>` : ""}${cg ? `<a href="${esc(cg)}" rel="noopener">CoinGecko</a>` : ""}<a href="https://www.geckoterminal.com/${esc(t.network)}/tokens/${esc(t.address)}" rel="noopener">GeckoTerminal</a>${links.map((l) => `<a href="${esc(l.url)}" rel="noopener">${esc(l.label)}</a>`).join("")}</div>
<div class="stats">${stat("Market cap", t.marketCap ? compact(t.marketCap) : "–")}${stat("Fully diluted value", compact(t.fdv))}${stat("Liquidity", compact(t.liquidity))}${stat("24h volume", compact(t.volume24h))}${Number.isFinite(t.supply) ? stat("Total supply", Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 2 }).format(t.supply)) : ""}</div>
${chartPool ? `<iframe title="${esc(t.symbol)} price chart" loading="lazy" src="https://www.geckoterminal.com/${esc(t.network)}/pools/${esc(chartPool.address)}?embed=1&info=0&swaps=1&light_chart=1"></iframe>` : ""}
<div class="card"><b>Pools</b><table><tr><th>Pool</th><th>DEX</th><th class="n">Liquidity</th><th class="n">24h volume</th><th class="n">24h</th></tr>${t.pools.slice(0, 8).map((p) => `<tr><td><a href="https://www.geckoterminal.com/${esc(t.network)}/pools/${esc(p.address)}">${esc(p.name)}</a></td><td>${esc(p.dex)}</td><td class="n">${compact(p.liquidity)}</td><td class="n">${compact(p.volume24h)}</td><td class="n ${p.change24h >= 0 ? "up" : "down"}">${pct(p.change24h)}</td></tr>`).join("")}</table></div>
<details class="card"><summary class="muted">What the data cost</summary>${ledgerHtml(h.g, esc)}</details>
<footer>${ATTRIBUTION} · updated ${esc(t.updatedAt.slice(11, 16))} UTC · <a href="/api/token">JSON</a></footer></main></body></html>`;
}

if (process.argv[1] === import.meta.filename) {
  const h = makeHub(process.env);
  console.log(`Data: ${h.g.mode}`);
  createServer(async (req, res) => {
    const path = new URL(req.url, "http://x").pathname;
    try {
      if (path === "/health") return res.writeHead(200).end("ok");
      if (path === "/api/token") return res.writeHead(200, { "content-type": "application/json", "access-control-allow-origin": "*" }).end(JSON.stringify(await h.load()));
      if (path === "/") return res.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(page(h, await h.load(), process.env));
      res.writeHead(404).end("Not found");
    } catch (e) {
      res.writeHead(502, { "content-type": "text/html; charset=utf-8" }).end(`<p style="font:16px system-ui;padding:40px">${esc(e.message)}</p>`);
    }
  }).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
