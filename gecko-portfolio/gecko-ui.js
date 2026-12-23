// The shared look of the CoinGecko starters: one stylesheet, a page shell with the data-source chip,
// and the data meter (what every call cost). Copied into each gecko-* starter by _kit/sync.py, so
// edit it here and run `python _kit/sync.py`.
import { ATTRIBUTION, micro } from "./gecko.js";

export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
export const cls = (n) => (n == null || !Number.isFinite(Number(n)) ? "" : Number(n) >= 0 ? "up" : "down");
export const hhmm = (t) => (t ? new Date(t).toISOString().slice(11, 16) + " UTC" : "");
export const short = (a) => `${String(a).slice(0, 6)}…${String(a).slice(-4)}`;

export const CSS = `
:root{--bg:#edf1f5;--panel:#fff;--ink:#0e1a24;--muted:#5b6b78;--line:#d6dee6;--soft:#f4f7fa;--accent:#0b6e8a;--up:#0f7b47;--down:#c2362b;--usdc:#2775ca;--radius:14px}
@media(prefers-color-scheme:dark){:root{--bg:#0c141b;--panel:#121d26;--ink:#e3ebf2;--muted:#8a9ba9;--line:#22313d;--soft:#172530;--accent:#4fb6d3;--up:#3ccf86;--down:#ff6b5e;--usdc:#6aa8ff}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 "Instrument Sans",system-ui,-apple-system,sans-serif;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}
a{color:var(--accent);text-decoration-thickness:1px;text-underline-offset:2px}
a:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:4px}
main{max-width:1080px;margin:0 auto;padding:28px 20px 56px}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:20px;flex-wrap:wrap;padding-bottom:22px;margin-bottom:22px;border-bottom:1px solid var(--line)}
.top h1{margin:0;font-size:1.9rem;line-height:1.15;font-weight:650;letter-spacing:-.02em}
.top p{margin:6px 0 0;color:var(--muted);max-width:62ch}
.chip{display:inline-flex;align-items:center;gap:8px;padding:7px 12px;border:1px solid var(--line);border-radius:99px;background:var(--panel);font-size:13px;white-space:nowrap}
.chip i{width:8px;height:8px;border-radius:50%;background:var(--muted)}
.chip.paid{border-color:var(--usdc);color:var(--usdc)}.chip.paid i{background:var(--usdc);box-shadow:0 0 0 3px color-mix(in srgb,var(--usdc) 22%,transparent)}
.chip.key i{background:var(--accent)}
.side{display:flex;flex-direction:column;align-items:flex-end;gap:6px}.side small{color:var(--muted);font-size:12.5px}
h2{font-size:1.05rem;font-weight:620;margin:30px 0 10px;letter-spacing:-.01em}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:16px 18px;margin:12px 0}
.panel>h2:first-child,.panel>h3:first-child{margin-top:0}
.panel h3{font-size:1rem;margin:0 0 6px;font-weight:620}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
@media(max-width:780px){.grid{grid-template-columns:1fr}}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin:14px 0}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:11px 14px}
.panel .stat{background:var(--soft);border-color:transparent}
.k{font-size:12.5px;color:var(--muted)}.v{font-size:1.15rem;font-weight:620;margin-top:2px}
.big{font-size:clamp(2.2rem,6vw,3.4rem);font-weight:650;letter-spacing:-.03em;line-height:1.05;margin:6px 0}
table{width:100%;border-collapse:collapse}
th,td{padding:9px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:baseline}
tr:last-child td{border-bottom:0}
th{font-size:12.5px;font-weight:500;color:var(--muted)}
.n{text-align:right;white-space:nowrap}
.up{color:var(--up)}.down{color:var(--down)}.bad{color:var(--down)}.muted{color:var(--muted)}
code{font:12.5px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace}
pre{background:#0e1a24;color:#e3ebf2;border:1px solid var(--line);padding:16px 18px;border-radius:12px;overflow:auto;font:13px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;margin:0}
iframe{display:block;width:100%;border:0;border-radius:10px;background:var(--soft)}
details>summary{cursor:pointer;color:var(--muted)}
.empty{color:var(--muted);padding:6px 0}
.warn{border-left:3px solid var(--down);padding:8px 12px;background:var(--panel);border-radius:0 10px 10px 0;color:var(--muted);font-size:14px}
.meter{margin-top:34px;border-top:2px solid var(--ink);padding-top:16px}
.meter-head{display:flex;justify-content:space-between;align-items:baseline;gap:16px;flex-wrap:wrap}
.meter-head h2{margin:0}
.meter-nums{display:flex;gap:26px;flex-wrap:wrap;margin:12px 0 6px}
.meter-nums b{display:block;font-size:1.6rem;font-weight:650;letter-spacing:-.02em}
.meter-nums span{font-size:12.5px;color:var(--muted)}
.meter table{font-size:13.5px}
.via{display:inline-block;padding:1px 8px;border-radius:99px;background:var(--soft);font-size:12px}
.via.x402{background:color-mix(in srgb,var(--usdc) 14%,transparent);color:var(--usdc)}
footer{margin-top:36px;padding-top:16px;border-top:1px solid var(--line);font-size:13px;color:var(--muted);display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}
@media(prefers-reduced-motion:no-preference){.chip.paid i{animation:pulse 2.4s ease-in-out infinite}@keyframes pulse{50%{opacity:.45}}}
`;

const FONTS = `<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin><link href="https://fonts.googleapis.com/css2?family=Instrument+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">`;

/** The data-source chip: how this app gets its CoinGecko data right now. */
export function sourceChip(g) {
  const m = String(g?.mode || "");
  if (/x402/.test(m)) return `<span class="chip paid" title="${esc(m)}"><i></i>Paid per call over x402</span>`;
  if (/API key/i.test(m)) return `<span class="chip key" title="${esc(m)}"><i></i>CoinGecko API key</span>`;
  return `<span class="chip" title="${esc(m)}"><i></i>Free public APIs</span>`;
}

/** The data meter: every call this app made, how it was made and what it cost. */
export function meter(g, { title = "What the data cost" } = {}) {
  const t = g?.totals || { calls: 0, paid: 0, spentMicro: 0, failed: 0 };
  const rows = (g?.ledger || []).slice(0, 10).map((e) => {
    const x402 = /^x402/.test(e.via);
    const cost = e.ok ? (e.costMicro ? micro(e.costMicro) : "free") : `<span class="bad">${esc(String(e.status || "error"))}</span>`;
    return `<tr><td class="muted">${esc(new Date(e.at).toISOString().slice(11, 19))}</td><td><code>${esc(e.path.length > 64 ? e.path.slice(0, 61) + "…" : e.path)}</code></td><td><span class="via${x402 ? " x402" : ""}"${e.error ? ` title="${esc(e.error)}"` : ""}>${esc(e.via)}</span></td><td class="n">${cost}</td></tr>`;
  }).join("");
  return `<section class="meter" aria-labelledby="meter-h"><div class="meter-head"><h2 id="meter-h">${esc(title)}</h2>${sourceChip(g)}</div>
<div class="meter-nums"><div><b>${micro(t.spentMicro || 0)}</b><span>USDC spent since start</span></div><div><b>${t.calls}</b><span>calls to CoinGecko</span></div><div><b>${t.paid}</b><span>paid per call</span></div>${t.failed ? `<div><b class="bad">${t.failed}</b><span>failed</span></div>` : ""}</div>
<p class="muted" style="margin:0 0 8px;font-size:13.5px">${esc(g?.mode || "")}</p>
${rows ? `<div class="panel" style="padding:4px 14px"><table><tr><th>Time (UTC)</th><th>Request</th><th>How</th><th class="n">Cost</th></tr>${rows}</table></div>` : '<p class="empty">No calls yet.</p>'}</section>`;
}

export const stat = (k, v, c = "") => `<div class="stat"><div class="k">${k}</div><div class="v ${c}">${v}</div></div>`;

/**
 * A whole page. `title` and `sub` head it; `side` adds a line under the chip (an update time, say);
 * `body` is the page; `g` feeds the chip and the meter; `refresh` reloads the page every n seconds.
 */
export function shell({ title, sub = "", side = "", body, g, refresh = 0, head = "", footer = "", meterTitle, accent }) {
  const acc = accent && /^(#[0-9a-f]{3,8}|[a-z]+)$/i.test(accent) ? `<style>:root{--accent:${accent}}</style>` : "";
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">${refresh ? `<meta http-equiv="refresh" content="${Number(refresh)}">` : ""}<title>${esc(title)}</title>${head}${FONTS}<style>${CSS}</style>${acc}</head><body><main>
<header class="top"><div><h1>${esc(title)}</h1>${sub ? `<p>${sub}</p>` : ""}</div><div class="side">${sourceChip(g)}${side ? `<small>${side}</small>` : ""}</div></header>
${body}
${g ? meter(g, meterTitle ? { title: meterTitle } : {}) : ""}
<footer><span>${ATTRIBUTION} · not affiliated with CoinGecko${footer ? ` · ${footer}` : ""}</span><span>Runs on <a href="https://clicloud.app" rel="noopener">CLI</a></span></footer>
</main></body></html>`;
}
