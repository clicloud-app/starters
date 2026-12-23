// The judge: parsing datasets, asking the model, routing items to people, and scoring agreement.
import { createHash, randomInt } from "node:crypto";

export const VERDICTS = ["keep", "correct", "discard"];

export const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS datasets (id BIGSERIAL PRIMARY KEY, name TEXT NOT NULL, rules TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())`,
  `CREATE TABLE IF NOT EXISTS items (
     id BIGSERIAL PRIMARY KEY,
     dataset_id BIGINT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
     input TEXT NOT NULL,
     label TEXT NOT NULL DEFAULT '',
     status TEXT NOT NULL DEFAULT 'pending',      -- pending, judged, review, reviewed, failed
     sampled BOOLEAN NOT NULL DEFAULT false,      -- picked for a blind check by a person
     verdict TEXT, correction TEXT, reason TEXT, confidence REAL, judged_at TIMESTAMPTZ,
     human_verdict TEXT, human_correction TEXT, reviewer TEXT, reviewed_at TIMESTAMPTZ,
     attempts INT NOT NULL DEFAULT 0
   )`,
  `CREATE INDEX IF NOT EXISTS items_queue ON items (status, id)`,
  `CREATE INDEX IF NOT EXISTS items_dataset ON items (dataset_id, id)`,
];

export function settings(env) {
  const num = (v, d, lo, hi) => { const n = Number(v); return Number.isFinite(n) && v !== "" && v != null ? Math.min(Math.max(n, lo), hi) : d; };
  return {
    reviewBelow: num(env.REVIEW_BELOW, 0.75, 0, 1),
    sampleRate: num(env.SAMPLE_RATE, 0.1, 0, 1),
    minSamples: Math.round(num(env.MIN_SAMPLES, 20, 1, 10_000)),
    qualifyAt: num(env.QUALIFY_AT, 0.9, 0, 1),
  };
}

/**
 * A dataset from pasted text: a JSON array, JSON Lines, or CSV with a header. Each item needs an input,
 * and may carry the label someone gave it (what the judge checks). Field names: input/text/prompt/question,
 * and label/output/answer/annotation.
 */
export function parseDataset(raw) {
  const text = String(raw || "").trim();
  if (!text) throw new Error("The dataset is empty.");
  const pick = (o) => {
    if (typeof o === "string") return { input: o, label: "" };
    const input = o.input ?? o.text ?? o.prompt ?? o.question;
    const label = o.label ?? o.output ?? o.answer ?? o.annotation ?? "";
    if (input == null || String(input).trim() === "") return null;
    const s = (v) => (typeof v === "string" ? v : JSON.stringify(v));
    return { input: s(input).slice(0, 20_000), label: s(label).slice(0, 20_000) };
  };
  let rows;
  if (text.startsWith("[")) rows = JSON.parse(text);
  else if (text.startsWith("{")) rows = text.split(/\r?\n/).filter((l) => l.trim()).map((l, i) => { try { return JSON.parse(l); } catch { throw new Error(`Line ${i + 1} isn't valid JSON.`); } });
  else rows = parseCsv(text);
  const items = rows.map(pick).filter(Boolean);
  if (!items.length) throw new Error("No items with an input found. Use fields like input and label.");
  if (items.length > 5000) throw new Error("Up to 5,000 items per dataset.");
  return items;
}

/** CSV with a header row; quoted fields with commas, quotes ("") and newlines are handled. */
export function parseCsv(text) {
  const rows = [];
  let row = [], field = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) {
      if (c === '"' && text[i + 1] === '"') { field += '"'; i++; }
      else if (c === '"') q = false;
      else field += c;
    } else if (c === '"') q = true;
    else if (c === ",") { row.push(field); field = ""; }
    else if (c === "\n" || c === "\r") { if (c === "\r" && text[i + 1] === "\n") i++; row.push(field); rows.push(row); row = []; field = ""; }
    else field += c;
  }
  if (field !== "" || row.length) { row.push(field); rows.push(row); }
  const [head, ...body] = rows.filter((r) => r.some((x) => x.trim() !== ""));
  if (!head) return [];
  const keys = head.map((h) => h.trim().toLowerCase());
  return body.map((r) => Object.fromEntries(keys.map((k, i) => [k, r[i] ?? ""])));
}

/** The model's instructions for one item. */
export function prompt(rules, item) {
  return [
    {
      role: "system",
      content:
        "You review AI training examples against the team's rules and decide what to do with each one. " +
        'Answer only with JSON: {"verdict": "keep" | "correct" | "discard", "correction": "the fixed label, only when verdict is correct", "reason": "one short sentence", "confidence": a number from 0 to 1}. ' +
        "keep: the label is right and the example is useful. correct: the example is useful but the label is wrong; give the fixed label. discard: the example is unusable (off-topic, broken, unsafe, duplicate-looking or impossible to label). " +
        "Be calibrated: use confidence below 0.7 when the rules don't clearly decide it.",
    },
    { role: "user", content: `Rules:\n${rules}\n\nExample input:\n${item.input}\n\nIts label:\n${item.label || "(none)"}` },
  ];
}

/** Reads the model's answer; anything malformed becomes a low-confidence "review" so a person decides. */
export function parseVerdict(content) {
  let j;
  const text = String(content).replace(/^```(?:json)?\s*|\s*```$/g, "");
  const obj = text.slice(text.indexOf("{"), text.lastIndexOf("}") + 1);
  try { j = JSON.parse(obj || text); } catch { return { verdict: null, reason: "The judge's answer wasn't valid JSON.", confidence: 0 }; }
  const verdict = VERDICTS.includes(j.verdict) ? j.verdict : null;
  const confidence = Math.min(Math.max(Number(j.confidence) || 0, 0), 1);
  return { verdict, correction: verdict === "correct" ? String(j.correction ?? "").slice(0, 20_000) : null, reason: String(j.reason ?? "").slice(0, 500), confidence: verdict ? confidence : 0 };
}

/** Where a judged item goes: a person reviews it when the judge is unsure, or as a random blind check. */
export function route(v, cfg, rand = () => randomInt(0, 1_000_000) / 1_000_000) {
  if (!v.verdict || v.confidence < cfg.reviewBelow) return { status: "review", sampled: false };
  if (rand() < cfg.sampleRate) return { status: "review", sampled: true };
  return { status: "judged", sampled: false };
}

/**
 * How far the judge can be trusted on this dataset: agreement on blind checks (the judge was confident, a
 * person decided without seeing its answer). Qualified once there are enough checks and agreement is high.
 */
export function agreement(rows, cfg) {
  const checks = rows.filter((r) => r.sampled && r.human_verdict && r.verdict);
  const agree = checks.filter((r) => r.human_verdict === r.verdict && (r.verdict !== "correct" || norm(r.human_correction) === norm(r.correction))).length;
  const rate = checks.length ? agree / checks.length : null;
  return { checks: checks.length, agree, rate, qualified: checks.length >= cfg.minSamples && rate !== null && rate >= cfg.qualifyAt, needed: Math.max(cfg.minSamples - checks.length, 0) };
}
const norm = (s) => String(s ?? "").trim().toLowerCase().replace(/\s+/g, " ");

/** An item's final answer: a person's decision always wins; the judge's counts only once it has qualified. */
export function finalOf(r, qualified) {
  if (r.human_verdict) return { verdict: r.human_verdict, label: r.human_verdict === "correct" ? r.human_correction : r.label, source: "person" };
  if (r.verdict && r.status === "judged" && qualified) return { verdict: r.verdict, label: r.verdict === "correct" ? r.correction : r.label, source: "judge" };
  return null;
}

/** The cleaned dataset (kept and corrected items) as JSON Lines, and a report with its SHA-256. */
export function exportDataset(dataset, rows, cfg) {
  const a = agreement(rows, cfg);
  const lines = [];
  const counts = { keep: 0, correct: 0, discard: 0, open: 0, byPerson: 0, byJudge: 0 };
  for (const r of rows) {
    const f = finalOf(r, a.qualified);
    if (!f) { counts.open++; continue; }
    counts[f.verdict]++;
    counts[f.source === "person" ? "byPerson" : "byJudge"]++;
    if (f.verdict !== "discard") lines.push(JSON.stringify({ input: r.input, label: f.label, decided_by: f.source }));
  }
  const body = lines.join("\n") + (lines.length ? "\n" : "");
  const report = {
    dataset: dataset.name, items: rows.length, ...counts,
    judge: { blindChecks: a.checks, agreement: a.rate, qualified: a.qualified },
    sha256: createHash("sha256").update(body).digest("hex"),
    rules: dataset.rules,
  };
  return { body, report };
}

/** Asks an OpenAI-compatible model to judge one item. */
/**
 * Optional request settings some OpenAI-compatible APIs refuse (Anthropic's rejects JSON mode, and newer
 * models reject temperature). When a provider says no to one, it's dropped and the call is made again.
 */
const OPTIONAL = { response_format: { type: "json_object" }, temperature: 0 };

export function makeModel(env, fetchFn = fetch) {
  const send = { ...OPTIONAL };
  const base = (env.OPENAI_BASE_URL || "https://api.openai.com/v1").replace(/\/$/, "");
  return {
    ready: !!env.OPENAI_API_KEY,
    model: env.AI_MODEL || "gpt-4o-mini",
    async judge(rules, item) {
      for (;;) {
        const r = await fetchFn(`${base}/chat/completions`, {
          method: "POST",
          headers: { "content-type": "application/json", authorization: `Bearer ${env.OPENAI_API_KEY}` },
          body: JSON.stringify({ model: env.AI_MODEL || "gpt-4o-mini", max_tokens: 400, ...send, messages: prompt(rules, item) }),
          signal: AbortSignal.timeout(60_000),
        });
        const j = await r.json().catch(() => ({}));
        const msg = j?.error?.message ?? "";
        const refused = r.status === 400 && Object.keys(send).find((k) => msg.includes(k));
        if (refused) { delete send[refused]; continue; }
        if (!r.ok) throw Object.assign(new Error(msg || `The model answered ${r.status}`), { status: r.status });
        return parseVerdict(j.choices?.[0]?.message?.content ?? "");
      }
    },
  };
}
