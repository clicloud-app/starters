// CoinGecko data for the Node starters (copied into each one by _kit/sync.py; edit it here).
//
// It picks the best way in, per request:
//   1. COINGECKO_API_KEY set: the CoinGecko API with your key (COINGECKO_PLAN=pro or demo, default demo).
//   2. CLI_PAY_URL and CLI_PAY_TOKEN set (turn on "Paying for APIs" for the app in CLI): CoinGecko's
//      pay-per-use x402 endpoints, paid in USDC from the project's CLI balance. No key, no wallet in the app.
//      Only the endpoints CoinGecko offers over x402 go this way; the rest use 3.
//   3. Otherwise the free public APIs (api.coingecko.com, and GeckoTerminal for onchain data), which are
//      rate-limited: fine to try a template, not for production.
//
// Data and attribution: CoinGecko (https://www.coingecko.com). Show "Data from CoinGecko" with a link
// wherever the data appears.

const PRO = "https://pro-api.coingecko.com/api/v3";
const DEMO = "https://api.coingecko.com/api/v3";
const GT = "https://api.geckoterminal.com/api/v2";

/** Paths CoinGecko sells over x402 (from its docs); `onchain/...` paths are GeckoTerminal data. */
const X402 = [
  /^simple\/price$/,
  /^onchain\/simple\/networks\/[^/]+\/token_price\/[^/]+$/,
  /^onchain\/search\/pools$/,
  /^onchain\/networks\/[^/]+\/trending_pools$/,
  /^onchain\/networks\/[^/]+\/tokens\/[^/]+$/,
];
export const sellsOverX402 = (path) => X402.some((re) => re.test(path.replace(/^\//, "")));

export const ATTRIBUTION = `Data from <a href="https://www.coingecko.com" rel="noopener">CoinGecko</a>`;

/**
 * A CoinGecko client. get(path, query) returns the parsed JSON; `ledger` records every call (how it
 * was made and what it cost) so an app can show what its data costs.
 */
export function gecko(env = process.env, fetchFn = fetch, now = () => Date.now()) {
  const key = env.COINGECKO_API_KEY || "";
  const plan = (env.COINGECKO_PLAN || "demo").toLowerCase() === "pro" ? "pro" : "demo";
  const pay = env.CLI_PAY_URL && env.CLI_PAY_TOKEN ? { url: env.CLI_PAY_URL, token: env.CLI_PAY_TOKEN } : null;
  const maxPrice = Number(env.X402_MAX_PRICE) || 20_000; // micro-USDC per call, CLI's fee included
  const ledger = [];
  const totals = { calls: 0, paid: 0, spentMicro: 0, failed: 0 };

  function route(path, opts = {}) {
    const p = path.replace(/^\//, "");
    if (key) return { via: plan === "pro" ? "api-key (pro)" : "api-key (demo)", url: `${plan === "pro" ? PRO : DEMO}/${p}`, headers: { [plan === "pro" ? "x-cg-pro-api-key" : "x-cg-demo-api-key"]: key } };
    if (pay && !opts.free && sellsOverX402(p)) return { via: "x402", url: `${PRO}/x402/${p}`, headers: {} };
    if (p.startsWith("onchain/")) return { via: "free (GeckoTerminal)", url: `${GT}/${p.slice("onchain/".length)}`, headers: { accept: "application/json;version=20230302" } };
    return { via: "free (CoinGecko)", url: `${DEMO}/${p}`, headers: {} };
  }

  function note(entry) {
    ledger.unshift(entry);
    if (ledger.length > 200) ledger.length = 200;
    totals.calls++;
    if (entry.costMicro) { totals.paid++; totals.spentMicro += entry.costMicro; }
    if (!entry.ok) totals.failed++;
  }

  async function get(path, query = {}) {
    try {
      return await call(route(path), path, query);
    } catch (e) {
      // CLI couldn't pay (no USDC in the project yet, daily cap reached, wallet not set up): answer from
      // the free APIs this time instead of failing, and keep the reason in the ledger.
      if (!e.payFailed) throw e;
      return call({ ...route(path, { free: true }), note: e.message }, path, query);
    }
  }

  async function call(r, path, query) {
    const qs = new URLSearchParams(Object.entries(query).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => [k, String(v)])).toString();
    const url = qs ? `${r.url}?${qs}` : r.url;
    const at = now();
    const p = `/${path.replace(/^\//, "")}`;
    const via = r.note ? `${r.via}, as paying failed` : r.via;
    let status, text, costMicro = 0;
    try {
      if (r.via === "x402") {
        const res = await fetchFn(pay.url, { method: "POST", headers: { authorization: `Bearer ${pay.token}`, "content-type": "application/json" }, body: JSON.stringify({ url, method: "GET", maxPrice }), signal: AbortSignal.timeout(45_000) });
        const out = await res.json().catch(() => ({}));
        if (!res.ok) throw Object.assign(new Error(out?.error?.message || `CLI couldn't pay for the request (${res.status})`), { status: res.status, code: out?.error?.code, payFailed: true });
        status = out.status;
        text = out.bodyEncoding === "base64" ? Buffer.from(out.body, "base64").toString("utf8") : out.body;
        costMicro = out.paid ? Number(out.paid.amount || 0) + Number(out.paid.fee || 0) : 0;
        // CoinGecko's x402 API is experimental: an error it didn't charge for falls back to the free API too.
        if (status >= 500 && !costMicro) throw Object.assign(new Error(`CoinGecko's x402 API answered ${status}`), { status, payFailed: true });
      } else {
        const res = await fetchFn(url, { headers: r.headers, signal: AbortSignal.timeout(20_000) });
        status = res.status;
        text = await res.text();
      }
      const ok = status >= 200 && status < 300;
      note({ at, path: p, via, status, ok, costMicro, ...(r.note ? { error: String(r.note).slice(0, 200) } : {}) });
      if (!ok) throw Object.assign(new Error(status === 429 ? "CoinGecko's rate limit: slow down, add an API key, or turn on paying for APIs" : `CoinGecko answered ${status}`), { status });
      return JSON.parse(text);
    } catch (e) {
      if (status === undefined) note({ at, path: p, via, status: e.status ?? 0, ok: false, costMicro: 0, error: String(e.message).slice(0, 200) });
      throw e;
    }
  }

  return {
    get,
    ledger,
    totals,
    /** How data is fetched right now, in plain words. */
    mode: key ? `CoinGecko API key (${plan})` : pay ? "x402 per call, paid from the CLI project's balance" : "free public APIs (rate-limited)",
    paying: !key && !!pay,
  };
}

/** USD with sensible precision: $1,234.56, $0.0001234. */
export function usd(n) {
  const x = Number(n);
  if (!Number.isFinite(x)) return "–";
  if (Math.abs(x) >= 1) return "$" + x.toLocaleString("en-US", { maximumFractionDigits: 2, minimumFractionDigits: 2 });
  if (x === 0) return "$0";
  return "$" + x.toPrecision(3);
}
export const compact = (n) => (Number.isFinite(Number(n)) ? "$" + Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 2 }).format(Number(n)) : "–");
export const pct = (n) => (Number.isFinite(Number(n)) ? `${Number(n) >= 0 ? "+" : ""}${Number(n).toFixed(2)}%` : "–");
export const micro = (m) => `$${(m / 1e6).toFixed(m < 10_000 ? 4 : 3)}`;

/** Sends a message to Telegram and/or a Discord (or Slack-compatible) webhook, when set. */
export async function notify(env, text, fetchFn = fetch) {
  const sent = [];
  if (env.TELEGRAM_BOT_TOKEN && env.TELEGRAM_CHAT_ID) {
    const r = await fetchFn(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ chat_id: env.TELEGRAM_CHAT_ID, text: text.slice(0, 4000), disable_web_page_preview: true }) }).catch(() => null);
    sent.push(["telegram", !!r?.ok]);
  }
  if (/^https:\/\//.test(env.DISCORD_WEBHOOK_URL || "")) {
    const r = await fetchFn(env.DISCORD_WEBHOOK_URL, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ content: text.slice(0, 1900) }) }).catch(() => null);
    sent.push(["discord", !!r?.ok]);
  }
  return sent;
}

/** A small "what your data cost" table, for any starter's page. */
export function ledgerHtml(g, esc) {
  const rows = g.ledger.slice(0, 12).map((e) => `<tr><td>${new Date(e.at).toISOString().slice(11, 19)}</td><td><code>${esc(e.path.length > 60 ? e.path.slice(0, 57) + "…" : e.path)}</code></td><td${e.error ? ` title="${esc(e.error)}"` : ""}>${esc(e.via)}</td><td class="n">${e.ok ? (e.costMicro ? micro(e.costMicro) : "free") : `<span class="bad">${esc(String(e.status || "error"))}</span>`}</td></tr>`).join("");
  return `<p class="muted">Data: ${esc(g.mode)} · ${g.totals.calls} calls${g.totals.paid ? ` · ${g.totals.paid} paid, ${micro(g.totals.spentMicro)} in all` : ""}</p>${rows ? `<table class="ledger"><tr><th>Time (UTC)</th><th>Request</th><th>How</th><th class="n">Cost</th></tr>${rows}</table>` : ""}`;
}
