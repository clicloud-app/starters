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
import { gecko, usd, pct, compact } from "./gecko.js";
import { shell, stat, esc, cls, hhmm, short } from "./gecko-ui.js";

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
      // Pool liquidity counts both sides of each pool, as GeckoTerminal shows it; the token's own
      // total_reserve_in_usd counts only this token's side, so it reads far lower.
      liquidity: Math.max(Number(t.total_reserve_in_usd) || 0, pools.reduce((n, p) => n + (p.liquidity || 0), 0)), volume24h: Number(t.volume_usd?.h24), supply: Number(t.normalized_total_supply ?? NaN), pools, updatedAt: new Date().toISOString(),
    };
    at = Date.now();
    return cache;
  }
  return { load, g, network, address };
}

export function page(h, t, env) {
  const links = parseLinks(env.LINKS);
  const cg = t.coingeckoId ? `https://www.coingecko.com/en/coins/${encodeURIComponent(t.coingeckoId)}` : null;
  const buy = safeUrl(env.BUY_URL);
  const chartPool = t.pools[0];
  const btn = "display:inline-block;padding:9px 16px;border-radius:99px;border:1.5px solid var(--accent);text-decoration:none;font-weight:600;font-size:14px";
  const head = `<meta name="description" content="${esc((env.ABOUT || `${t.name} on ${t.network}`).slice(0, 160))}"><meta property="og:title" content="${esc(t.name)} (${esc(t.symbol)})">${t.image ? `<meta property="og:image" content="${esc(t.image)}">` : ""}`;
  const body = `<div style="display:flex;align-items:center;gap:16px;flex-wrap:wrap">${t.image ? `<img src="${esc(t.image)}" alt="" width="64" height="64" style="border-radius:50%">` : ""}<div><div class="big">${usd(t.priceUsd)}</div><div class="${cls(t.change24h)}" style="font-weight:600">${pct(t.change24h)} in 24h</div></div></div>
${env.ABOUT ? `<p style="max-width:66ch;font-size:16px">${esc(env.ABOUT)}</p>` : ""}
<div style="display:flex;flex-wrap:wrap;gap:8px;margin:18px 0">${buy ? `<a style="${btn};background:var(--accent);color:var(--panel)" href="${esc(buy)}" rel="noopener">Buy ${esc(t.symbol)}</a>` : ""}${cg ? `<a style="${btn}" href="${esc(cg)}" rel="noopener">CoinGecko</a>` : ""}<a style="${btn}" href="https://www.geckoterminal.com/${esc(t.network)}/tokens/${esc(t.address)}" rel="noopener">GeckoTerminal</a>${links.map((l) => `<a style="${btn}" href="${esc(l.url)}" rel="noopener">${esc(l.label)}</a>`).join("")}</div>
<div class="stats">${stat("Market cap", t.marketCap ? compact(t.marketCap) : "–")}${stat("Fully diluted value", compact(t.fdv))}${stat("Liquidity", compact(t.liquidity))}${stat("24h volume", compact(t.volume24h))}${Number.isFinite(t.supply) ? stat("Total supply", Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 2 }).format(t.supply)) : ""}</div>
${chartPool ? `<iframe style="height:460px" title="${esc(t.symbol)} price chart" loading="lazy" src="https://www.geckoterminal.com/${esc(t.network)}/pools/${esc(chartPool.address)}?embed=1&info=0&swaps=1&light_chart=1"></iframe>` : ""}
<section class="panel"><h2>Pools</h2><table><tr><th>Pool</th><th>DEX</th><th class="n">Liquidity</th><th class="n">24h volume</th><th class="n">24h</th></tr>${t.pools.slice(0, 8).map((p) => `<tr><td><a href="https://www.geckoterminal.com/${esc(t.network)}/pools/${esc(p.address)}">${esc(p.name)}</a></td><td>${esc(p.dex)}</td><td class="n">${compact(p.liquidity)}</td><td class="n">${compact(p.volume24h)}</td><td class="n ${cls(p.change24h)}">${pct(p.change24h)}</td></tr>`).join("")}</table></section>`;
  return shell({
    title: `${t.name} (${t.symbol})`, g: h.g, head, body, accent: env.ACCENT,
    sub: `On ${esc(t.network)} · <code>${esc(t.address)}</code>`,
    side: `Updated ${esc(t.updatedAt.slice(11, 16))} UTC`,
    footer: `<a href="/api/token">JSON</a>`,
  });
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
