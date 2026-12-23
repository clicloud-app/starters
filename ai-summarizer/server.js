// An AI summarizer: paste text or a web page's address and get a short summary and key points.
// A page for people, and POST /api/summarize for code: {"text": "..."} or {"url": "https://..."}.
// Variables: OPENAI_BASE_URL, OPENAI_API_KEY, AI_MODEL (CLI sets them: its AI models, or your OpenAI key),
// STYLE (optional: how to summarize, e.g. "for a busy executive").
import { createServer } from "node:http";

const MAX_INPUT = 40_000;

/** Turns HTML into readable text: drops scripts, styles and tags, keeps paragraph breaks. */
export function htmlToText(html) {
  return String(html)
    .replace(/<(script|style|noscript|svg|nav|footer|header)[\s\S]*?<\/\1>/gi, " ")
    .replace(/<\/(p|div|h[1-6]|li|br|tr)>/gi, "\n")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&#39;|&apos;/g, "'").replace(/&quot;/g, '"')
    .replace(/[ \t]+/g, " ").replace(/\n\s*\n+/g, "\n\n").trim();
}

/** Only public http(s) pages: no localhost, private ranges or bare IPs, so the app can't be used to reach internal services. */
export function safeUrl(raw) {
  let u;
  try { u = new URL(raw); } catch { return null; }
  if (!/^https?:$/.test(u.protocol) || u.username || u.password) return null;
  const h = u.hostname.toLowerCase();
  if (h === "localhost" || h.endsWith(".internal") || h.endsWith(".local") || /^[\d.]+$/.test(h) || h.includes(":") || !h.includes(".")) return null;
  return u;
}

export function makeSummarizer(env, fetchFn = fetch) {
  const base = (env.OPENAI_BASE_URL || "https://api.openai.com/v1").replace(/\/$/, "");
  const style = env.STYLE || "for someone who has one minute";
  return async function summarize({ text, url }) {
    let source = typeof text === "string" ? text : "";
    if (!source && url) {
      let u = safeUrl(url);
      if (!u) return { status: 400, body: { error: "Give a public http(s) page address." } };
      // Follow up to 3 redirects by hand, checking each address, so a redirect can't lead somewhere internal.
      let r = null;
      for (let hop = 0; hop < 4 && u; hop++) {
        r = await fetchFn(u, { redirect: "manual", headers: { "user-agent": "Mozilla/5.0 (compatible; Summarizer)" }, signal: AbortSignal.timeout(10_000) }).catch(() => null);
        const next = r && r.status >= 300 && r.status < 400 && r.headers?.get?.("location");
        if (!next) break;
        u = safeUrl(new URL(next, u).href);
        r = null;
      }
      if (!r?.ok) return { status: 422, body: { error: "Couldn't open that page." } };
      source = htmlToText(await r.text());
    }
    source = source.trim().slice(0, MAX_INPUT);
    if (source.length < 40) return { status: 400, body: { error: "Give some text (at least a couple of sentences) or a page address." } };
    if (!env.OPENAI_API_KEY) return { status: 503, body: { error: "No AI model is set up: add OPENAI_API_KEY, or turn on CLI's AI models." } };
    const ask = (jsonMode) => fetchFn(`${base}/chat/completions`, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${env.OPENAI_API_KEY}` },
      body: JSON.stringify({
        model: env.AI_MODEL || "gpt-4o-mini",
        max_tokens: 700,
        ...(jsonMode ? { response_format: { type: "json_object" } } : {}),
        messages: [
          { role: "system", content: `Summarize the user's text ${style}. Answer only with JSON: {"summary": "2-3 sentences", "points": ["up to 5 short key points"]}. Use the text's language.` },
          { role: "user", content: source },
        ],
      }),
    });
    // JSON mode where the provider has it; some OpenAI-compatible APIs (Anthropic's) refuse it, so ask again without.
    let r = await ask(true);
    let j = await r.json().catch(() => ({}));
    if (!r.ok && r.status === 400 && /response_format/i.test(j?.error?.message ?? "")) { r = await ask(false); j = await r.json().catch(() => ({})); }
    if (!r.ok) return { status: 502, body: { error: j?.error?.message ?? "The model didn't answer." } };
    let out;
    const content = String(j.choices?.[0]?.message?.content ?? "").replace(/^```(?:json)?\s*|\s*```$/g, "");
    try { out = JSON.parse(content.slice(content.indexOf("{"), content.lastIndexOf("}") + 1) || content); } catch { out = { summary: content, points: [] }; }
    return { status: 200, body: { summary: String(out.summary ?? ""), points: Array.isArray(out.points) ? out.points.slice(0, 5).map(String) : [], chars: source.length } };
  };
}

const PAGE = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Summarizer</title>
<style>body{margin:0;font:17px/1.55 system-ui,sans-serif;background:#eef1ee;color:#18211c}main{max-width:720px;margin:0 auto;padding:40px 20px}h1{margin:0 0 4px}textarea,input{width:100%;box-sizing:border-box;padding:12px;border:1px solid #c9d1cb;border-radius:10px;font:inherit;background:#fff}textarea{min-height:180px}button{margin-top:12px;padding:12px 20px;border:0;border-radius:10px;background:#1f5135;color:#fff;font:inherit;font-weight:600;cursor:pointer}button:disabled{opacity:.6}.or{margin:12px 0;color:#5a665e}#out{margin-top:24px;background:#fff;border-radius:12px;padding:4px 20px;display:none}#out.on{display:block}.err{color:#9b1c1c}</style></head>
<body><main><h1>Summarizer</h1><p>Paste text, or a link to a page, and get the gist.</p>
<form id="f"><textarea id="text" placeholder="Paste an article, email or document…" aria-label="Text"></textarea><p class="or">or</p><input id="url" type="url" placeholder="https://…" aria-label="Page address"><button id="go">Summarize</button></form>
<section id="out" aria-live="polite"></section>
<script>
const f=document.getElementById('f'),out=document.getElementById('out'),go=document.getElementById('go');
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);
f.onsubmit=async e=>{e.preventDefault();go.disabled=true;go.textContent='Summarizing…';out.className='on';out.innerHTML='<p>Reading…</p>';
try{const r=await fetch('/api/summarize',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({text:document.getElementById('text').value,url:document.getElementById('url').value})});const j=await r.json();
out.innerHTML=r.ok?'<h2>Summary</h2><p>'+esc(j.summary)+'</p>'+(j.points.length?'<h2>Key points</h2><ul>'+j.points.map(p=>'<li>'+esc(p)+'</li>').join('')+'</ul>':''):'<p class="err">'+esc(j.error)+'</p>';}
catch{out.innerHTML='<p class="err">Something went wrong. Try again.</p>';}go.disabled=false;go.textContent='Summarize';};
</script></main></body></html>`;

if (process.argv[1] === import.meta.filename) {
  const summarize = makeSummarizer(process.env);
  createServer(async (req, res) => {
    const path = new URL(req.url, "http://x").pathname;
    if (path === "/health") return res.end("ok");
    if (path === "/" && req.method === "GET") return res.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(PAGE);
    if (path === "/api/summarize" && req.method === "POST") {
      let b = "";
      req.on("data", (c) => { b += c; if (b.length > MAX_INPUT * 2) req.destroy(); });
      req.on("end", async () => {
        let body;
        try { body = JSON.parse(b || "{}"); } catch { return res.writeHead(400, { "content-type": "application/json" }).end('{"error":"Send JSON."}'); }
        try { const r = await summarize(body); res.writeHead(r.status, { "content-type": "application/json" }).end(JSON.stringify(r.body)); }
        catch (e) { console.error(e); res.writeHead(500, { "content-type": "application/json" }).end('{"error":"Something went wrong."}'); }
      });
      return;
    }
    res.writeHead(404).end("Not found");
  }).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
