// A token indexer on Base: reads every Transfer of one ERC-20 into Postgres and keeps holders' balances,
// so you can show top holders, recent transfers and any wallet's history without paying an indexing
// service. It catches up from START_BLOCK, then follows new blocks.
//   GET /                  a page: top holders and recent transfers
//   GET /api/stats         token, holders, transfers, indexed-to block
//   GET /api/holders       top holders (?limit=, up to 500)
//   GET /api/transfers     recent transfers (?address= for one wallet, ?limit=)
// Variables: DATABASE_URL (CLI sets it), TOKEN_ADDRESS, START_BLOCK (the token's deploy block; if unset
// it starts 50,000 blocks back, so balances only count transfers since then), CONFIRMATIONS (default 3),
// RPC_URL (your Base RPC, strongly recommended for big tokens), NETWORK (base or base-sepolia).
import { createServer } from "node:http";
import { formatUnits, parseAbi, parseAbiItem } from "viem";
import { client, explorer, isAddress, logsInChunks } from "./chain.js";

const TRANSFER = parseAbiItem("event Transfer(address indexed from, address indexed to, uint256 value)");
const ERC20 = parseAbi(["function decimals() view returns (uint8)", "function symbol() view returns (string)", "function name() view returns (string)"]);
const ZERO = "0x0000000000000000000000000000000000000000";
export const SCHEMA = [
  "CREATE TABLE IF NOT EXISTS transfers (block BIGINT NOT NULL, tx TEXT NOT NULL, log_index INT NOT NULL, from_addr TEXT NOT NULL, to_addr TEXT NOT NULL, value NUMERIC(78,0) NOT NULL, PRIMARY KEY (tx, log_index))",
  "CREATE INDEX IF NOT EXISTS transfers_from ON transfers (from_addr, block DESC)",
  "CREATE INDEX IF NOT EXISTS transfers_to ON transfers (to_addr, block DESC)",
  "CREATE INDEX IF NOT EXISTS transfers_block ON transfers (block DESC)",
  "CREATE TABLE IF NOT EXISTS balances (address TEXT PRIMARY KEY, balance NUMERIC(78,0) NOT NULL)",
  "CREATE INDEX IF NOT EXISTS balances_top ON balances (balance DESC)",
  "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
];

/** The balance changes a batch of Transfer logs makes: address → delta (the zero address is skipped). */
export function deltas(logs) {
  const d = new Map();
  const add = (a, v) => { if (a === ZERO) return; d.set(a, (d.get(a) ?? 0n) + v); };
  for (const l of logs) { add(l.args.from.toLowerCase(), -l.args.value); add(l.args.to.toLowerCase(), l.args.value); }
  return d;
}

export class Indexer {
  constructor(db, env, c = client(env)) { this.db = db; this.env = env; this.c = c; this.token = env.TOKEN_ADDRESS; this.info = null; this.lastError = null; this.head = null; }
  async meta(key) { return (await this.db.query("SELECT value FROM meta WHERE key = $1", [key])).rows[0]?.value ?? null; }
  async setMeta(client, key, value) { await client.query("INSERT INTO meta (key, value) VALUES ($1, $2) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", [key, String(value)]); }
  async tokenInfo() {
    if (this.info) return this.info;
    const [decimals, symbol, name] = await Promise.all(["decimals", "symbol", "name"].map((f) => this.c.readContract({ address: this.token, abi: ERC20, functionName: f })));
    return (this.info = { decimals: Number(decimals), symbol, name });
  }
  /** Saves a batch and the balances it changes in one transaction, then records how far it got. */
  async save(logs, toBlock) {
    const conn = this.db.connect ? await this.db.connect() : this.db;
    try {
      await conn.query("BEGIN");
      const fresh = [];
      for (const l of logs) {
        const r = await conn.query("INSERT INTO transfers (block, tx, log_index, from_addr, to_addr, value) VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT DO NOTHING RETURNING tx", [Number(l.blockNumber), l.transactionHash, l.logIndex, l.args.from.toLowerCase(), l.args.to.toLowerCase(), l.args.value.toString()]);
        if (r.rows.length) fresh.push(l);
      }
      for (const [address, delta] of deltas(fresh)) await conn.query("INSERT INTO balances (address, balance) VALUES ($1, $2) ON CONFLICT (address) DO UPDATE SET balance = balances.balance + EXCLUDED.balance", [address, delta.toString()]);
      await conn.query("DELETE FROM balances WHERE balance = 0");
      await this.setMeta(conn, "indexed_to", toBlock);
      await conn.query("COMMIT");
    } catch (e) {
      await conn.query("ROLLBACK").catch(() => {});
      throw e;
    } finally {
      conn.release?.();
    }
  }
  async step() {
    const latest = await this.c.getBlockNumber();
    this.head = latest;
    const safe = latest - BigInt(Number(this.env.CONFIRMATIONS ?? 3));
    let from = await this.meta("indexed_to");
    if (from === null) {
      const start = this.env.START_BLOCK ? BigInt(this.env.START_BLOCK) : (safe > 50_000n ? safe - 50_000n : 0n);
      await this.setMeta(this.db, "start_block", start);
      from = start - 1n;
    }
    const next = BigInt(from) + 1n;
    if (next > safe) return 0;
    const to = next + 20_000n > safe ? safe : next + 19_999n;
    let n = 0;
    await logsInChunks(this.c, { address: this.token, event: TRANSFER, fromBlock: next, toBlock: to, onChunk: async (logs, end) => { await this.save(logs, end); n += logs.length; } });
    return n;
  }
  async run() {
    for (;;) {
      try {
        const before = await this.meta("indexed_to");
        await this.step();
        this.lastError = null;
        const after = await this.meta("indexed_to");
        if (before === after) await new Promise((r) => setTimeout(r, 4000));
      } catch (e) {
        this.lastError = String(e.shortMessage || e.message || e);
        console.error(this.lastError);
        await new Promise((r) => setTimeout(r, 10_000));
      }
    }
  }
}

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const short = (a) => `${a.slice(0, 6)}…${a.slice(-4)}`;

export function makeHandler(db, indexer, env) {
  const ex = explorer(env);
  return async (req, res) => {
    const url = new URL(req.url, "http://x");
    const json = (status, body) => res.writeHead(status, { "content-type": "application/json", "access-control-allow-origin": "*" }).end(JSON.stringify(body));
    const limit = Math.min(Math.max(Number(url.searchParams.get("limit")) || 50, 1), 500);
    try {
      if (url.pathname === "/health") return json(200, { ok: true, lastError: indexer.lastError });
      if (!isAddress(env.TOKEN_ADDRESS)) return json(503, { error: "Set TOKEN_ADDRESS to the ERC-20 on Base to index." });
      const info = await indexer.tokenInfo();
      const fmt = (v) => formatUnits(BigInt(v), info.decimals);
      const stats = async () => {
        const [h, t] = await Promise.all([db.query("SELECT count(*)::int AS n FROM balances WHERE balance > 0"), db.query("SELECT count(*)::int AS n FROM transfers")]);
        return { token: { address: env.TOKEN_ADDRESS, ...info }, holders: h.rows[0].n, transfers: t.rows[0].n, startBlock: Number(await indexer.meta("start_block")), indexedTo: Number(await indexer.meta("indexed_to")), head: indexer.head === null ? null : Number(indexer.head), lastError: indexer.lastError };
      };
      const holders = async (n) => (await db.query("SELECT address, balance::text AS balance FROM balances WHERE balances.balance > 0 ORDER BY balances.balance DESC LIMIT $1", [n])).rows.map((r) => ({ address: r.address, balance: fmt(r.balance) }));
      const transfers = async (n, address) => {
        const a = address?.toLowerCase();
        const { rows } = a ? await db.query("SELECT * FROM transfers WHERE from_addr = $1 OR to_addr = $1 ORDER BY block DESC, log_index DESC LIMIT $2", [a, n]) : await db.query("SELECT * FROM transfers ORDER BY block DESC, log_index DESC LIMIT $1", [n]);
        return rows.map((r) => ({ block: Number(r.block), tx: r.tx, from: r.from_addr, to: r.to_addr, value: fmt(r.value) }));
      };
      if (url.pathname === "/api/stats") return json(200, await stats());
      if (url.pathname === "/api/holders") return json(200, { holders: await holders(limit) });
      if (url.pathname === "/api/transfers") {
        const address = url.searchParams.get("address");
        if (address && !isAddress(address)) return json(400, { error: "address must be a 0x address." });
        return json(200, { transfers: await transfers(limit, address) });
      }
      if (url.pathname === "/") {
        const [s, top, recent] = await Promise.all([stats(), holders(25), transfers(25)]);
        const behind = s.head && s.indexedTo ? s.head - s.indexedTo : null;
        return res.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${esc(info.symbol)} holders</title>
<style>body{margin:0;font:15px/1.5 system-ui,sans-serif;background:#f4f6fa;color:#0d1526}main{max-width:1000px;margin:0 auto;padding:32px 18px}h1{margin:0}.sub{color:#5a6478;margin:4px 0 22px}.stats{display:flex;gap:28px;flex-wrap:wrap;margin-bottom:24px}.stats b{display:block;font-size:1.5rem}.cols{display:grid;grid-template-columns:1fr 1fr;gap:20px}@media(max-width:760px){.cols{grid-template-columns:1fr}}section{background:#fff;border-radius:10px;padding:6px 16px 12px}table{width:100%;border-collapse:collapse}td{padding:7px 4px;border-bottom:1px solid #edf0f5;font-variant-numeric:tabular-nums}td.n{text-align:right}a{color:#0047d9;text-decoration:none}</style></head><body><main>
<h1>${esc(info.name)} (${esc(info.symbol)})</h1><p class="sub"><a href="${ex}/token/${esc(env.TOKEN_ADDRESS)}">${esc(env.TOKEN_ADDRESS)}</a> · counted from block ${s.startBlock.toLocaleString()}${behind === null ? "" : behind > 50 ? ` · catching up, ${behind.toLocaleString()} blocks behind` : " · up to date"}${s.lastError ? " · last error: " + esc(s.lastError.slice(0, 120)) : ""}</p>
<div class="stats"><div><b>${s.holders.toLocaleString()}</b>holders</div><div><b>${s.transfers.toLocaleString()}</b>transfers</div><div><b>${s.indexedTo ? s.indexedTo.toLocaleString() : "…"}</b>indexed to block</div></div>
<div class="cols"><section><h2>Top holders</h2><table>${top.map((h, i) => `<tr><td>${i + 1}</td><td><a href="${ex}/address/${h.address}">${short(h.address)}</a></td><td class="n">${Number(h.balance).toLocaleString(undefined, { maximumFractionDigits: 2 })}</td></tr>`).join("") || "<tr><td>Indexing…</td></tr>"}</table></section>
<section><h2>Recent transfers</h2><table>${recent.map((t) => `<tr><td><a href="${ex}/tx/${t.tx}">${t.block}</a></td><td>${short(t.from)} → ${short(t.to)}</td><td class="n">${Number(t.value).toLocaleString(undefined, { maximumFractionDigits: 2 })}</td></tr>`).join("") || "<tr><td>Indexing…</td></tr>"}</table></section></div>
<p class="sub">JSON: <a href="/api/stats">/api/stats</a> · <a href="/api/holders">/api/holders</a> · <a href="/api/transfers">/api/transfers</a></p></main></body></html>`);
      }
      json(404, { error: "Not found" });
    } catch (e) {
      console.error(e);
      json(502, { error: "Couldn't read the index just now." });
    }
  };
}

if (process.argv[1] === import.meta.filename) {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.DATABASE_URL });
  for (const s of SCHEMA) await db.query(s);
  const indexer = new Indexer(db, process.env);
  createServer(makeHandler(db, indexer, process.env)).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
  if (isAddress(process.env.TOKEN_ADDRESS)) indexer.run();
  else console.log("Set TOKEN_ADDRESS to start indexing.");
}
