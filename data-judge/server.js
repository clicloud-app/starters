// Data Judge: an AI judge for training data. Paste a dataset and the rules for a good example; the judge
// marks each one keep, correct or discard with a reason and a confidence. Unsure cases, plus a random
// blind sample of confident ones, go to people. The judge's own verdicts only count once it agrees with
// people often enough on the blind checks. Export the cleaned dataset with a quality report.
//
// Inspired by Sapien's approach to trustworthy training data (https://www.sapien.io): AI judges that must
// match expert decisions before they score a dataset, with experts spot-checking a sample blind. This
// starter isn't made by or affiliated with Sapien; we plan to connect it to Sapien's SDK or API once one
// is public.
//
//   /admin                        datasets: add one, see progress, export (ADMIN_KEY)
//   /review                       the review queue for people (REVIEW_KEY, or ADMIN_KEY)
//   POST /api/judge               {"rules": "...", "input": "...", "label": "..."}: one judgement, paid per
//                                 call over x402 by CLI's paywall (people and AI agents)
//   GET  /api/datasets/:id/export?key=ADMIN_KEY   cleaned JSON Lines; &report=1 for the quality report
// Variables: DATABASE_URL (CLI sets it), ADMIN_KEY, REVIEW_KEY, OPENAI_BASE_URL / OPENAI_API_KEY / AI_MODEL
// (CLI's AI models, or your key), REVIEW_BELOW (0.75), SAMPLE_RATE (0.1), MIN_SAMPLES (20), QUALIFY_AT (0.9).
import { createServer } from "node:http";
import { timingSafeEqual } from "node:crypto";
import { SCHEMA, VERDICTS, agreement, exportDataset, finalOf, makeModel, parseDataset, route, settings } from "./judge.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const same = (a, b) => !!a && !!b && a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));
const pct = (x) => (x == null ? "–" : `${Math.round(x * 100)}%`);
const CREDIT = `Inspired by <a href="https://www.sapien.io" rel="noopener">Sapien</a>'s approach to trustworthy training data. Not made by or affiliated with Sapien; we plan to connect it to Sapien's SDK or API once one is public.`;

const shell = (title, inner) => `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>${esc(title)}</title>
<style>
body{margin:0;font:15px/1.55 system-ui,sans-serif;background:#f5f4ef;color:#1d1c19}main{max-width:980px;margin:0 auto;padding:32px 20px 48px}
h1{font-size:1.6rem;margin:0 0 4px}h2{font-size:1.1rem;margin:28px 0 8px}.muted{color:#6b6860}a{color:#1f4fd1}
.card{background:#fff;border:1px solid #e5e2d8;border-radius:12px;padding:16px 18px;margin:12px 0}
table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:8px 6px;border-bottom:1px solid #eeebe2;vertical-align:top}th{font-size:12px;color:#6b6860;font-weight:600}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
input,textarea{width:100%;box-sizing:border-box;padding:10px;border:1px solid #d9d5c9;border-radius:8px;font:inherit;background:#fff}textarea{min-height:120px;font:13px/1.5 ui-monospace,monospace}
button{padding:10px 16px;border:0;border-radius:8px;background:#1d1c19;color:#fff;font:inherit;font-weight:600;cursor:pointer}button.ghost{background:#ebe8df;color:#1d1c19}
.tag{display:inline-block;padding:1px 8px;border-radius:99px;font-size:12px;font-weight:600}.keep{background:#dcf2e3;color:#14532d}.correct{background:#fdf0cf;color:#7a4b00}.discard{background:#fbe0dc;color:#8a1c0e}.open{background:#ebe8df;color:#4a4740}
.ok{color:#14532d;font-weight:600}.warn{color:#7a4b00;font-weight:600}
pre{white-space:pre-wrap;word-break:break-word;background:#f7f6f1;border-radius:8px;padding:10px;margin:6px 0;font:13px/1.5 ui-monospace,monospace}
.row{display:flex;gap:8px;flex-wrap:wrap}.row>*{flex:1}.bar{height:8px;background:#ebe8df;border-radius:99px;overflow:hidden}.bar span{display:block;height:100%;background:#1d1c19}
footer{margin-top:40px;font-size:13px;color:#6b6860}
</style></head><body><main>${inner}<footer>${CREDIT}</footer></main></body></html>`;

const readForm = (req) => new Promise((ok, no) => { let b = ""; req.on("data", (c) => { b += c; if (b.length > 5_000_000) { no(new Error("too big")); req.destroy(); } }); req.on("end", () => ok(new URLSearchParams(b))); });
const readJson = (req) => new Promise((ok) => { let b = ""; req.on("data", (c) => { b += c; if (b.length > 200_000) req.destroy(); }); req.on("end", () => { try { ok(JSON.parse(b || "{}")); } catch { ok(null); } }); });

export class Judge {
  constructor(db, env, model = makeModel(env)) { this.db = db; this.env = env; this.cfg = settings(env); this.model = model; this.lastError = null; }

  async addDataset(name, rules, raw) {
    const items = parseDataset(raw);
    if (!String(rules || "").trim()) throw new Error("Write the rules: what makes an example good, and what its label should be.");
    const { rows } = await this.db.query("INSERT INTO datasets (name, rules) VALUES ($1, $2) RETURNING id", [String(name || "Untitled").slice(0, 120), String(rules).slice(0, 10_000)]);
    const id = rows[0].id;
    for (let i = 0; i < items.length; i += 500) {
      const chunk = items.slice(i, i + 500);
      const vals = chunk.map((_, k) => `($1, $${k * 2 + 2}, $${k * 2 + 3})`).join(",");
      await this.db.query(`INSERT INTO items (dataset_id, input, label) VALUES ${vals}`, [id, ...chunk.flatMap((x) => [x.input, x.label])]);
    }
    return { id: Number(id), items: items.length };
  }

  /** Judges up to n pending items. Returns how many it judged. */
  async step(n = 5) {
    if (!this.model.ready) return 0;
    const { rows } = await this.db.query("SELECT i.id, i.input, i.label, d.rules FROM items i JOIN datasets d ON d.id = i.dataset_id WHERE i.status = 'pending' AND i.attempts < 3 ORDER BY i.id LIMIT $1", [n]);
    for (const r of rows) {
      try {
        const v = await this.model.judge(r.rules, r);
        const to = route(v, this.cfg);
        await this.db.query("UPDATE items SET verdict = $2, correction = $3, reason = $4, confidence = $5, status = $6, sampled = $7, judged_at = now() WHERE id = $1", [r.id, v.verdict, v.correction, v.reason, v.confidence, to.status, to.sampled]);
      } catch (e) {
        this.lastError = e.message;
        await this.db.query("UPDATE items SET attempts = attempts + 1, status = CASE WHEN attempts + 1 >= 3 THEN 'review' ELSE status END, reason = $2 WHERE id = $1", [r.id, `The judge couldn't answer: ${String(e.message).slice(0, 200)}`]);
        if (e.status === 401 || e.status === 429) break;
      }
    }
    return rows.length;
  }

  async run() {
    for (;;) {
      let n = 0;
      try { n = await this.step(); } catch (e) { this.lastError = e.message; console.error(e); }
      await new Promise((r) => setTimeout(r, n ? 200 : 3000));
    }
  }

  async summary(id) {
    const d = (await this.db.query("SELECT * FROM datasets WHERE id = $1", [id])).rows[0];
    if (!d) return null;
    const rows = (await this.db.query("SELECT * FROM items WHERE dataset_id = $1 ORDER BY id", [id])).rows;
    const a = agreement(rows, this.cfg);
    const c = { total: rows.length, pending: 0, review: 0, keep: 0, correct: 0, discard: 0, open: 0 };
    for (const r of rows) {
      if (r.status === "pending") c.pending++;
      if (r.status === "review") c.review++;
      const f = finalOf(r, a.qualified);
      if (f) c[f.verdict]++; else if (r.status !== "pending") c.open++;
    }
    const failed = rows.filter((r) => r.status === "review" && !r.verdict && !r.human_verdict).length;
    return { dataset: d, rows, agreement: a, counts: c, failed };
  }

  /** The next item for a person: low-confidence first, then blind checks. Blind checks never show the judge's answer. */
  async nextReview() {
    return (await this.db.query("SELECT i.*, d.name, d.rules FROM items i JOIN datasets d ON d.id = i.dataset_id WHERE i.status = 'review' ORDER BY i.sampled, i.id LIMIT 1")).rows[0] ?? null;
  }

  /** Puts items the judge couldn't answer (no verdict, no person yet) back in the queue. */
  async retryFailed(datasetId) {
    const r = await this.db.query("UPDATE items SET status = 'pending', attempts = 0, reason = NULL WHERE dataset_id = $1 AND verdict IS NULL AND human_verdict IS NULL AND status = 'review'", [datasetId]);
    return r.rowCount;
  }

  async review(id, verdict, correction, reviewer) {
    if (!VERDICTS.includes(verdict)) throw new Error("Pick keep, correct or discard.");
    if (verdict === "correct" && !String(correction || "").trim()) throw new Error("Write the corrected label.");
    await this.db.query("UPDATE items SET human_verdict = $2, human_correction = $3, reviewer = $4, reviewed_at = now(), status = 'reviewed' WHERE id = $1 AND status = 'review'", [id, verdict, verdict === "correct" ? String(correction).slice(0, 20_000) : null, String(reviewer || "").slice(0, 80)]);
  }
}

const SAMPLE = `{"input": "The battery died after two days and support never answered.", "label": "negative"}
{"input": "Arrived quickly, works exactly as described. Would buy again.", "label": "positive"}
{"input": "It's fine I guess, does the job.", "label": "positive"}
{"input": "asdkjh qwe 123", "label": "neutral"}`;

export function makeHandler(judge, env) {
  const cfg = judge.cfg;
  return async (req, res) => {
    const url = new URL(req.url, "http://x");
    const html = (status, body) => res.writeHead(status, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" }).end(body);
    const json = (status, body) => res.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify(body));
    const isAdmin = (k) => same(k || "", env.ADMIN_KEY || "");
    const isReviewer = (k) => isAdmin(k) || same(k || "", env.REVIEW_KEY || "");
    try {
      if (url.pathname === "/health") return json(200, { ok: true, model: judge.model.ready, lastError: judge.lastError });

      if (url.pathname === "/") {
        if (!String(req.headers.accept || "").includes("text/html")) return json(200, { name: "Data Judge", judge: "POST /api/judge {rules, input, label} → {verdict, correction, reason, confidence}; paid per call over x402", verdicts: VERDICTS });
        return html(200, shell("Data Judge", `<h1>Data Judge</h1><p class="muted">An AI judge for training data: keep, correct or discard each example, with people checking it blind.</p>
<div class="card"><b>For the team:</b> <a href="/admin">Datasets</a> · <a href="/review">Review queue</a><br><b>For code and agents:</b> <code>POST /api/judge</code> with <code>{"rules", "input", "label"}</code>, paid per call in USDC over x402.</div>`));
      }

      if (url.pathname === "/api/judge" && req.method === "POST") {
        if (!judge.model.ready) return json(503, { error: "No AI model is set up: turn on CLI's AI models or set OPENAI_API_KEY." });
        const b = await readJson(req);
        if (!b || typeof b.rules !== "string" || !b.rules.trim() || b.input == null || String(b.input).trim() === "") return json(400, { error: "Send JSON with rules and input (and the label to check)." });
        const v = await judge.model.judge(b.rules.slice(0, 10_000), { input: String(b.input).slice(0, 20_000), label: String(b.label ?? "").slice(0, 20_000) });
        return json(200, { ...v, needsPerson: !v.verdict || v.confidence < cfg.reviewBelow });
      }

      const ex = url.pathname.match(/^\/api\/datasets\/(\d+)\/export$/);
      if (ex) {
        if (!isAdmin(url.searchParams.get("key"))) return json(401, { error: "Add ?key=ADMIN_KEY." });
        const s = await judge.summary(ex[1]);
        if (!s) return json(404, { error: "No such dataset." });
        const { body, report } = exportDataset(s.dataset, s.rows, cfg);
        if (url.searchParams.get("report")) return json(200, report);
        return res.writeHead(200, { "content-type": "application/x-ndjson", "content-disposition": `attachment; filename="dataset-${ex[1]}-clean.jsonl"`, "x-sha256": report.sha256 }).end(body);
      }

      if (url.pathname === "/admin") {
        const form = req.method === "POST" ? await readForm(req) : null;
        const key = form ? form.get("key") : url.searchParams.get("key");
        if (!env.ADMIN_KEY) return html(503, shell("Setup", "<h1>Set ADMIN_KEY first</h1>"));
        if (!isAdmin(key)) return html(200, shell("Datasets", `<h1>Datasets</h1><form method="post" class="row"><input type="password" name="key" placeholder="ADMIN_KEY" aria-label="Admin key"><button>Open</button></form>`));
        let msg = "";
        if (form?.get("retry")) { const n = await judge.retryFailed(Number(form.get("retry"))); msg = `<p class="ok">${n} item${n === 1 ? "" : "s"} back with the judge.</p>`; }
        if (form?.get("data")) {
          try { const r = await judge.addDataset(form.get("name"), form.get("rules"), form.get("data")); msg = `<p class="ok">Added ${r.items} items. The judge is working through them.</p>`; }
          catch (e) { msg = `<p class="warn">${esc(e.message)}</p>`; }
        }
        const sets = (await judge.db.query("SELECT id FROM datasets ORDER BY id DESC LIMIT 20")).rows;
        const cards = [];
        for (const { id } of sets) {
          const s = await judge.summary(id);
          const a = s.agreement, c = s.counts;
          const done = c.total ? (c.total - c.pending) / c.total : 0;
          cards.push(`<div class="card"><div class="row" style="align-items:baseline"><h2 style="margin:0">${esc(s.dataset.name)}</h2><span class="muted" style="flex:0">${c.total} items</span></div>
<div class="bar" title="judged"><span style="width:${Math.round(done * 100)}%"></span></div>
<table><tr><th>Judged</th><th>Waiting for a person</th><th>Keep</th><th>Correct</th><th>Discard</th><th>Undecided</th><th>Judge vs people (blind)</th></tr>
<tr><td>${c.total - c.pending} / ${c.total}</td><td>${c.review}</td><td><span class="tag keep">${c.keep}</span></td><td><span class="tag correct">${c.correct}</span></td><td><span class="tag discard">${c.discard}</span></td><td><span class="tag open">${c.open}</span></td>
<td>${a.checks ? `${pct(a.rate)} of ${a.checks}` : "no checks yet"}<br>${a.qualified ? '<span class="ok">Qualified: its verdicts count</span>' : `<span class="warn">Not qualified yet${a.needed ? `: ${a.needed} more blind checks` : `: needs ${pct(cfg.qualifyAt)}`}</span>`}</td></tr></table>
${s.failed ? `<form method="post" style="margin:8px 0"><input type="hidden" name="key" value="${esc(key)}"><input type="hidden" name="retry" value="${id}"><button class="ghost">Judge again: ${s.failed} the judge couldn't answer</button></form>` : ""}
<p><a href="/api/datasets/${id}/export?key=${encodeURIComponent(key)}">Download the cleaned dataset</a> · <a href="/api/datasets/${id}/export?key=${encodeURIComponent(key)}&report=1">Quality report</a></p></div>`);
        }
        return html(200, shell("Datasets", `<h1>Datasets</h1><p class="muted">${judge.model.ready ? `Judge: ${esc(judge.model.model)}. ` : '<span class="warn">No AI model set up yet: turn on CLI\'s AI models or set OPENAI_API_KEY.</span> '}Unsure under ${pct(cfg.reviewBelow)} confidence goes to people; ${pct(cfg.sampleRate)} of the rest are checked blind. The judge qualifies at ${pct(cfg.qualifyAt)} agreement over ${cfg.minSamples} checks.</p>${msg}
${cards.join("") || '<p class="muted">No datasets yet.</p>'}
<h2>Add a dataset</h2><form method="post" class="card"><input type="hidden" name="key" value="${esc(key)}">
<label>Name<input name="name" placeholder="Product reviews, batch 1" required></label><br><br>
<label>Rules: what a good example is, and what its label should be<textarea name="rules" required placeholder="Each input is a product review. The label is its sentiment: positive, negative or neutral. Discard text that isn't a review."></textarea></label><br><br>
<label>Items: JSON Lines, a JSON array, or CSV with input and label columns<textarea name="data" required>${esc(SAMPLE)}</textarea></label><br>
<button>Add and start judging</button></form>`));
      }

      if (url.pathname === "/review") {
        const form = req.method === "POST" ? await readForm(req) : null;
        const key = form ? form.get("key") : url.searchParams.get("key");
        if (!env.ADMIN_KEY && !env.REVIEW_KEY) return html(503, shell("Setup", "<h1>Set REVIEW_KEY or ADMIN_KEY first</h1>"));
        if (!isReviewer(key)) return html(200, shell("Review", `<h1>Review queue</h1><form method="post" class="row"><input type="password" name="key" placeholder="REVIEW_KEY" aria-label="Review key"><button>Open</button></form>`));
        let msg = "";
        if (form?.get("item")) {
          try {
            await judge.review(Number(form.get("item")), form.get("verdict"), form.get("correction"), form.get("reviewer"));
            const done = (await judge.db.query("SELECT verdict, sampled FROM items WHERE id = $1", [form.get("item")])).rows[0];
            msg = done?.sampled ? `<p class="muted">Saved. The judge had said <span class="tag ${esc(done.verdict)}">${esc(done.verdict)}</span> (that was a blind check).</p>` : `<p class="muted">Saved.</p>`;
          } catch (e) { msg = `<p class="warn">${esc(e.message)}</p>`; }
        }
        const it = await judge.nextReview();
        const left = (await judge.db.query("SELECT count(*)::int AS n FROM items WHERE status = 'review'")).rows[0].n;
        if (!it) return html(200, shell("Review", `<h1>Review queue</h1>${msg}<p>Nothing waiting. New items arrive as the judge works.</p>`));
        const hint = it.sampled ? `<p class="muted">Blind check: decide without the judge's answer. It's shown after you save.</p>` : `<p class="muted">The judge was unsure${it.verdict ? `: it leaned <span class="tag ${esc(it.verdict)}">${esc(it.verdict)}</span> at ${pct(it.confidence)}` : ""}. ${esc(it.reason || "")}</p>`;
        return html(200, shell("Review", `<h1>Review queue</h1><p class="muted">${left} waiting · ${esc(it.name)}</p>${msg}
<div class="card"><b>Rules</b><pre>${esc(it.rules)}</pre><b>Input</b><pre>${esc(it.input)}</pre><b>Label</b><pre>${esc(it.label || "(none)")}</pre>${hint}
<form method="post"><input type="hidden" name="key" value="${esc(key)}"><input type="hidden" name="item" value="${it.id}">
<div class="row"><button name="verdict" value="keep">Keep</button><button name="verdict" value="discard" class="ghost">Discard</button></div><br>
<label>Or correct the label<div class="row"><input name="correction" placeholder="The right label"><button name="verdict" value="correct" class="ghost" style="flex:0 0 auto">Correct</button></div></label>
<br><input name="reviewer" placeholder="Your name (optional)" aria-label="Your name"></form></div>`));
      }
      json(404, { error: "Not found" });
    } catch (e) {
      console.error(e);
      json(500, { error: "Something went wrong." });
    }
  };
}

if (process.argv[1] === import.meta.filename) {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.DATABASE_URL });
  for (const s of SCHEMA) await db.query(s);
  const judge = new Judge(db, process.env);
  if (!judge.model.ready) console.log("No AI model yet: turn on CLI's AI models or set OPENAI_API_KEY. Datasets can be added; judging starts once a model is set.");
  createServer(makeHandler(judge, process.env)).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
  judge.run();
}
