// Gecko Portfolio: what your Base wallets hold and what it's worth, with alerts when it moves.
// Balances are read straight from Base (no keys, read-only); prices come from CoinGecko, paid per call
// over x402 from the CLI project's balance when "Paying for APIs" is on, or with your API key.
//
//   GET /            the portfolio: total, per wallet, per token, 24h change
//   GET /api/state   the same as JSON
// Variables: WALLETS ("label:0xaddress" pairs, comma-separated), TOKENS (extra Base token addresses to
// count, on top of the common ones), ALERT_PCT (alert when the total moves this much in 24h, default 5),
// EVERY_MINUTES (default 10), TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID and/or DISCORD_WEBHOOK_URL,
// RPC_URL (your Base RPC, recommended), COINGECKO_API_KEY (optional).
import { createServer } from "node:http";
import { erc20Abi, formatUnits, getAddress } from "viem";
import { client, isAddress } from "./chain.js";
import { gecko, notify, ledgerHtml, usd, pct, compact, ATTRIBUTION } from "./gecko.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

/** Common tokens on Base, counted for every wallet. ETH is the native coin. */
export const COMMON = [
  ["USDC", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"],
  ["WETH", "0x4200000000000000000000000000000000000006"],
  ["cbBTC", "0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf"],
  ["cbETH", "0x2Ae3F1Ec7F1F5012CFEab0185bfc7aa3cf0DEc22"],
  ["AERO", "0x940181a94A35A4569E4529A3CDfB74e38FD98631"],
  ["VIRTUAL", "0x0b3e328455c4059EEb9e3f84b5543F74E24e7E1b"],
  ["DEGEN", "0x4ed4E862860beD51a9570b96d89aF5E1B0Efefed"],
];
const WETH = "0x4200000000000000000000000000000000000006";

/** "Main:0xabc, 0xdef" → [{label, address}] (unlabelled ones get "Wallet 2" and so on). */
export function parseWallets(raw) {
  return String(raw || "").split(",").map((s) => s.trim()).filter(Boolean).map((s, i) => {
    const [a, b] = s.includes(":") ? s.split(":") : [null, s];
    return { label: (a || `Wallet ${i + 1}`).trim().slice(0, 40), address: b.trim() };
  }).filter((w) => isAddress(w.address)).slice(0, 20).map((w) => ({ ...w, address: getAddress(w.address) }));
}

export function makePortfolio(env, { g = gecko(env), c = client(env), send = (t) => notify(env, t) } = {}) {
  const wallets = parseWallets(env.WALLETS);
  const extra = String(env.TOKENS || "").split(",").map((s) => s.trim()).filter(isAddress).map((a) => [null, getAddress(a)]);
  const tokens = [...COMMON, ...extra.filter(([, a]) => !COMMON.some(([, b]) => b.toLowerCase() === a.toLowerCase()))].slice(0, 30);
  const alertPct = Number(env.ALERT_PCT) || 5;
  const state = { wallets: [], total: 0, change24h: null, updatedAt: null, error: null, alerts: [] };
  let lastAlertDay = null;
  const meta = new Map(); // address -> { symbol, decimals }

  async function tokenMeta() {
    const missing = tokens.filter(([, a]) => !meta.has(a));
    if (!missing.length) return;
    const res = await c.multicall({ allowFailure: true, contracts: missing.flatMap(([, a]) => [{ address: a, abi: erc20Abi, functionName: "symbol" }, { address: a, abi: erc20Abi, functionName: "decimals" }]) });
    missing.forEach(([label, a], i) => meta.set(a, { symbol: label || res[i * 2].result || "?", decimals: Number(res[i * 2 + 1].result ?? 18) }));
  }

  async function check() {
    try {
      if (!wallets.length) throw new Error("Set WALLETS to the Base addresses to track.");
      await tokenMeta();
      const calls = wallets.flatMap((w) => tokens.map(([, a]) => ({ address: a, abi: erc20Abi, functionName: "balanceOf", args: [w.address] })));
      const [balances, eth] = await Promise.all([c.multicall({ allowFailure: true, contracts: calls }), Promise.all(wallets.map((w) => c.getBalance({ address: w.address })))]);
      // Price only what someone holds: fewer, cheaper calls. CoinGecko takes up to 30 addresses at once.
      const held = new Set([WETH]);
      wallets.forEach((_, wi) => tokens.forEach(([, a], ti) => { if ((balances[wi * tokens.length + ti].result ?? 0n) > 0n) held.add(a); }));
      const tp = await g.get(`onchain/simple/networks/base/token_price/${[...held].join(",")}`, { include_24hr_price_change: true });
      const prices = tp?.data?.attributes?.token_prices ?? {};
      const changes = tp?.data?.attributes?.h24_price_change_percentage ?? {};
      const price = (a) => Number(prices[a.toLowerCase()] ?? prices[a] ?? NaN);
      const change = (a) => Number(changes[a.toLowerCase()] ?? changes[a] ?? NaN);
      let total = 0, before = 0;
      state.wallets = wallets.map((w, wi) => {
        const rows = [];
        const add = (symbol, address, amount) => {
          if (amount <= 0) return;
          const p = price(address), ch = change(address), value = Number.isFinite(p) ? amount * p : null;
          rows.push({ symbol, address, amount, price: p, change24h: ch, value });
        };
        add("ETH", WETH, Number(formatUnits(eth[wi], 18)));
        tokens.forEach(([, a], ti) => { const raw = balances[wi * tokens.length + ti].result ?? 0n; if (raw > 0n) add(meta.get(a).symbol, a, Number(formatUnits(raw, meta.get(a).decimals))); });
        rows.sort((x, y) => (y.value ?? 0) - (x.value ?? 0));
        const value = rows.reduce((s, r) => s + (r.value ?? 0), 0);
        const prev = rows.reduce((s, r) => s + (r.value != null && Number.isFinite(r.change24h) ? r.value / (1 + r.change24h / 100) : r.value ?? 0), 0);
        total += value; before += prev;
        return { ...w, value, change24h: prev ? (value / prev - 1) * 100 : null, rows };
      });
      state.total = total;
      state.change24h = before ? (total / before - 1) * 100 : null;
      state.updatedAt = Date.now();
      state.error = null;
      const day = new Date().toISOString().slice(0, 10);
      if (Number.isFinite(state.change24h) && Math.abs(state.change24h) >= alertPct && lastAlertDay !== day) {
        lastAlertDay = day;
        const msg = `Your portfolio is ${pct(state.change24h)} in 24h: ${usd(total)} now.`;
        state.alerts.unshift({ at: Date.now(), msg });
        await send(msg);
      }
    } catch (e) {
      state.error = e.shortMessage || e.message;
    }
    return state;
  }
  return { state, check, g, wallets, tokens };
}

const CSS = `body{margin:0;font:15px/1.5 system-ui,sans-serif;background:#f4f6fb;color:#0f1626}main{max-width:900px;margin:0 auto;padding:30px 20px 48px}h1{margin:0;font-size:1.5rem}.total{font-size:2.6rem;font-weight:800;margin:6px 0 0;font-variant-numeric:tabular-nums}h2{font-size:1.05rem;margin:0}.muted{color:#5b647a}.card{background:#fff;border:1px solid #e1e6f0;border-radius:12px;padding:14px 16px;margin:14px 0}table{width:100%;border-collapse:collapse;margin-top:6px}td,th{padding:7px 6px;border-bottom:1px solid #eef1f6;text-align:left}th{font-size:12px;color:#5b647a}.n{text-align:right;font-variant-numeric:tabular-nums}.up{color:#11703a}.down{color:#b3261e}.bad{color:#b3261e}.row{display:flex;justify-content:space-between;align-items:baseline}a{color:#2459c9}code{font-size:12px}footer{margin-top:28px;font-size:13px;color:#5b647a}`;
const cls = (n) => (Number(n) >= 0 ? "up" : "down");

export function page(p) {
  const s = p.state;
  const wallets = s.wallets.map((w) => `<div class="card"><div class="row"><h2>${esc(w.label)} <a class="muted" href="https://basescan.org/address/${esc(w.address)}"><code>${esc(w.address.slice(0, 6))}…${esc(w.address.slice(-4))}</code></a></h2><div><b>${usd(w.value)}</b> <span class="${cls(w.change24h)}">${pct(w.change24h)}</span></div></div>
<table><tr><th>Token</th><th class="n">Amount</th><th class="n">Price</th><th class="n">24h</th><th class="n">Value</th></tr>${w.rows.map((r) => `<tr><td>${esc(r.symbol)}</td><td class="n">${r.amount.toLocaleString("en-US", { maximumFractionDigits: 4 })}</td><td class="n">${usd(r.price)}</td><td class="n ${cls(r.change24h)}">${pct(r.change24h)}</td><td class="n">${r.value == null ? "–" : usd(r.value)}</td></tr>`).join("") || '<tr><td class="muted">Nothing held</td></tr>'}</table></div>`).join("");
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="refresh" content="120"><title>Portfolio</title><style>${CSS}</style></head><body><main>
<h1>Portfolio</h1><div class="total">${usd(s.total)}</div><p class="muted"><span class="${cls(s.change24h)}">${pct(s.change24h)}</span> in 24h · ${s.wallets.length} wallet${s.wallets.length === 1 ? "" : "s"} on Base · ${s.updatedAt ? `updated ${esc(new Date(s.updatedAt).toISOString().slice(11, 16))} UTC` : "loading…"}${s.error ? ` · <span class="bad">${esc(s.error)}</span>` : ""}</p>
${wallets}
<div class="card"><h2>What the data cost</h2>${ledgerHtml(p.g, esc)}</div>
<footer>Balances read from Base. Prices: ${ATTRIBUTION}. Tokens counted: ETH, ${esc(p.tokens.map(([l]) => l).filter(Boolean).join(", "))}${p.tokens.some(([l]) => !l) ? " and your TOKENS" : ""}.</footer></main></body></html>`;
}

if (process.argv[1] === import.meta.filename) {
  const p = makePortfolio(process.env);
  const every = Math.max(Number(process.env.EVERY_MINUTES) || 10, 2);
  console.log(`Data: ${p.g.mode}`);
  const loop = async () => { await p.check(); setTimeout(loop, every * 60_000); };
  loop();
  createServer((req, res) => {
    const path = new URL(req.url, "http://x").pathname;
    if (path === "/health") return res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ ok: true, updatedAt: p.state.updatedAt, error: p.state.error }));
    if (path === "/api/state") return res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ ...p.state, data: { mode: p.g.mode, ...p.g.totals } }));
    if (path === "/") return res.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(page(p));
    res.writeHead(404).end("Not found");
  }).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
