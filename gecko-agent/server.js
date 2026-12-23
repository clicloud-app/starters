// Gecko Agent Kit: a market agent that runs on CLI around the clock and pays for its own CoinGecko data.
// Every few minutes it checks your watchlist (coins and Base tokens) and the trending pools on a network,
// keeps a live board, and alerts you on big moves. With "Paying for APIs" turned on for the app in CLI,
// each CoinGecko call is paid per request over x402 from the project's balance: no API key, and no wallet
// in the app. The board shows every call and what it cost.
//
//   GET /            the board: watchlist, trending pools, and what the data cost
//   GET /api/state   the same as JSON, for other agents and apps
// Variables: COINS (CoinGecko ids, default bitcoin,ethereum,solana), TOKENS (Base token addresses),
// NETWORK (GeckoTerminal network id, default base), EVERY_MINUTES (default 5), MOVE_ALERT_PCT (default 5),
// TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID and/or DISCORD_WEBHOOK_URL for alerts, COINGECKO_API_KEY (optional).
import { createServer } from "node:http";
import { gecko, notify, usd, pct, compact } from "./gecko.js";
import { shell, esc, cls, hhmm, short } from "./gecko-ui.js";

const list = (v, d) => String(v || d).split(",").map((s) => s.trim()).filter(Boolean);

export function makeAgent(env, g = gecko(env), send = (t) => notify(env, t)) {
  const coins = list(env.COINS, "bitcoin,ethereum,solana").slice(0, 50);
  const tokens = list(env.TOKENS, "").filter((a) => /^0x[0-9a-fA-F]{40}$/.test(a)).slice(0, 30);
  const network = env.NETWORK || "base";
  const movePct = Number(env.MOVE_ALERT_PCT) || 5;
  const state = { coins: [], tokens: [], trending: [], updatedAt: null, error: null, alerts: [] };
  const alerted = new Map(); // id -> day it was last alerted, so each move alerts once a day

  async function check() {
    try {
      const price = coins.length ? await g.get("simple/price", { ids: coins.join(","), vs_currencies: "usd", include_24hr_change: true }) : {};
      state.coins = coins.filter((id) => price[id]).map((id) => ({ id, usd: price[id].usd, change24h: price[id].usd_24h_change }));
      if (tokens.length) {
        const tp = await g.get(`onchain/simple/networks/${network}/token_price/${tokens.join(",")}`, { include_24hr_price_change: true });
        const prices = tp?.data?.attributes?.token_prices ?? {};
        const changes = tp?.data?.attributes?.h24_price_change_percentage ?? {};
        state.tokens = tokens.map((a) => ({ address: a, usd: Number(prices[a.toLowerCase()] ?? prices[a]), change24h: Number(changes[a.toLowerCase()] ?? changes[a]) }));
      }
      const tr = await g.get(`onchain/networks/${network}/trending_pools`, { page: 1 });
      state.trending = (tr?.data ?? []).slice(0, 10).map((p) => ({
        name: p.attributes.name, address: p.attributes.address, priceUsd: Number(p.attributes.base_token_price_usd),
        change24h: Number(p.attributes.price_change_percentage?.h24), volume24h: Number(p.attributes.volume_usd?.h24), liquidity: Number(p.attributes.reserve_in_usd),
      }));
      state.updatedAt = Date.now();
      state.error = null;
      const day = new Date().toISOString().slice(0, 10);
      for (const x of [...state.coins.map((c) => ({ id: c.id, label: c.id, ...c })), ...state.tokens.map((t) => ({ id: t.address, label: `${t.address.slice(0, 6)}…${t.address.slice(-4)}`, ...t }))]) {
        if (Number.isFinite(x.change24h) && Math.abs(x.change24h) >= movePct && alerted.get(x.id) !== day) {
          alerted.set(x.id, day);
          const msg = `${x.label} is ${pct(x.change24h)} in 24h, now ${usd(x.usd)}`;
          state.alerts.unshift({ at: Date.now(), msg });
          state.alerts.length = Math.min(state.alerts.length, 50);
          await send(msg);
        }
      }
    } catch (e) {
      state.error = e.message;
    }
    return state;
  }
  return { state, check, g, coins, tokens, network, movePct };
}

export function page(a) {
  const s = a.state;
  const tokenLink = (t) => `<a href="https://www.geckoterminal.com/${esc(a.network)}/tokens/${esc(t.address)}"><code>${esc(short(t.address))}</code></a>`;
  const watch = [
    ...s.coins.map((c) => `<tr><td><b>${esc(c.id)}</b></td><td class="n">${usd(c.usd)}</td><td class="n ${cls(c.change24h)}">${pct(c.change24h)}</td></tr>`),
    ...s.tokens.map((t) => `<tr><td>${tokenLink(t)}</td><td class="n">${usd(t.usd)}</td><td class="n ${cls(t.change24h)}">${pct(t.change24h)}</td></tr>`),
  ].join("");
  const alerts = s.alerts.slice(0, 8).map((x) => `<tr><td class="muted">${esc(new Date(x.at).toISOString().slice(5, 16).replace("T", " "))}</td><td>${esc(x.msg)}</td></tr>`).join("");
  const trending = s.trending.map((p) => `<tr><td><a href="https://www.geckoterminal.com/${esc(a.network)}/pools/${esc(p.address)}">${esc(p.name)}</a></td><td class="n">${usd(p.priceUsd)}</td><td class="n ${cls(p.change24h)}">${pct(p.change24h)}</td><td class="n">${compact(p.volume24h)}</td><td class="n">${compact(p.liquidity)}</td></tr>`).join("");
  const body = `${s.error ? `<p class="warn">${esc(s.error)}</p>` : ""}
<div class="grid"><section class="panel"><h2>Watchlist</h2><table><tr><th>Coin or token</th><th class="n">Price</th><th class="n">24h</th></tr>${watch || '<tr><td class="empty">Set COINS or TOKENS</td></tr>'}</table></section>
<section class="panel"><h2>Alerts</h2>${alerts ? `<table>${alerts}</table>` : `<p class="empty">No moves of ${esc(a.movePct)}% or more yet today.</p>`}</section></div>
<section class="panel"><h2>Trending pools on ${esc(a.network)}</h2><table><tr><th>Pool</th><th class="n">Price</th><th class="n">24h</th><th class="n">Volume 24h</th><th class="n">Liquidity</th></tr>${trending || '<tr><td class="empty">Loading…</td></tr>'}</table></section>`;
  return shell({
    title: "Gecko Agent", g: a.g, refresh: 60, body,
    sub: `Watches prices and trending pools every ${esc(a.every)} minutes and alerts on moves of ${esc(a.movePct)}% or more in 24h.`,
    side: s.updatedAt ? `Updated ${esc(hhmm(s.updatedAt))}` : "First check running…",
    footer: `<a href="/api/state">JSON</a>`,
  });
}

if (process.argv[1] === import.meta.filename) {
  const a = makeAgent(process.env);
  a.every = Math.max(Number(process.env.EVERY_MINUTES) || 5, 1);
  console.log(`Data: ${a.g.mode}`);
  const loop = async () => { await a.check(); setTimeout(loop, a.every * 60_000); };
  loop();
  createServer((req, res) => {
    const path = new URL(req.url, "http://x").pathname;
    if (path === "/health") return res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ ok: true, updatedAt: a.state.updatedAt, error: a.state.error }));
    if (path === "/api/state") return res.writeHead(200, { "content-type": "application/json", "access-control-allow-origin": "*" }).end(JSON.stringify({ ...a.state, data: { mode: a.g.mode, ...a.g.totals } }));
    if (path === "/") return res.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(page(a));
    res.writeHead(404).end("Not found");
  }).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
