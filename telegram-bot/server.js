// A Telegram bot. It answers /start, /help and /ping, and replies to anything else: with an AI model
// when one is set up (CLI's AI models, or your OpenAI key), otherwise by echoing it back.
// It asks Telegram for new messages (long polling), so it needs no public webhook. GET /health for CLI.
// Variables: TELEGRAM_BOT_TOKEN (from @BotFather), SYSTEM_PROMPT, and for AI replies OPENAI_BASE_URL,
// OPENAI_API_KEY and AI_MODEL (CLI sets them when the AI gateway is on). ALLOWED_USERS (optional):
// comma-separated Telegram user IDs; when set, only they get AI replies.
import { createServer } from "node:http";

const API = "https://api.telegram.org";
const HISTORY = 12;

export function makeBot(env, { fetchFn = fetch, log = console } = {}) {
  const token = env.TELEGRAM_BOT_TOKEN || "";
  const ai = env.OPENAI_API_KEY ? { base: (env.OPENAI_BASE_URL || "https://api.openai.com/v1").replace(/\/$/, ""), key: env.OPENAI_API_KEY, model: env.AI_MODEL || "gpt-4o-mini" } : null;
  const system = env.SYSTEM_PROMPT || "You are a friendly, concise assistant in a Telegram chat. Keep replies short.";
  const allowed = new Set(String(env.ALLOWED_USERS || "").split(",").map((s) => s.trim()).filter(Boolean));
  const chats = new Map();
  const state = { offset: 0, lastOkAt: 0, handled: 0 };

  const tg = async (method, body) => {
    const r = await fetchFn(`${API}/bot${token}/${method}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json();
    if (!j.ok) throw new Error(`${method}: ${j.description ?? r.status}`);
    return j.result;
  };

  async function think(chatId, text) {
    const history = chats.get(chatId) ?? [];
    history.push({ role: "user", content: text.slice(0, 4000) });
    const r = await fetchFn(`${ai.base}/chat/completions`, { method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${ai.key}` }, body: JSON.stringify({ model: ai.model, max_tokens: 600, messages: [{ role: "system", content: system }, ...history.slice(-HISTORY)] }) });
    const j = await r.json();
    if (!r.ok) throw new Error(j?.error?.message ?? "The model didn't answer");
    const reply = j.choices?.[0]?.message?.content?.trim() || "…";
    history.push({ role: "assistant", content: reply });
    chats.set(chatId, history.slice(-HISTORY));
    return reply;
  }

  /** The reply to one message (null: say nothing). */
  async function reply(msg) {
    const text = (msg.text || "").trim();
    if (!text) return null;
    const cmd = text.split(/\s/)[0].split("@")[0].toLowerCase();
    if (cmd === "/start" || cmd === "/help") return `Hi${msg.from?.first_name ? " " + msg.from.first_name : ""}! ${ai ? "Ask me anything." : "Send me a message and I'll echo it back."}\n\n/ping checks I'm awake.\n/reset forgets our conversation.`;
    if (cmd === "/ping") return "pong";
    if (cmd === "/reset") { chats.delete(msg.chat.id); return "Done, I've forgotten our conversation."; }
    if (!ai) return text;
    if (allowed.size && !allowed.has(String(msg.from?.id))) return "Sorry, I only answer people on my list.";
    try { return await think(msg.chat.id, text); } catch (e) { log.error(e); return "I couldn't think of an answer just now. Try again in a minute."; }
  }

  async function pollOnce() {
    const updates = await tg("getUpdates", { offset: state.offset, timeout: 25, allowed_updates: ["message"] });
    state.lastOkAt = Date.now();
    for (const u of updates) {
      state.offset = u.update_id + 1;
      if (!u.message) continue;
      const out = await reply(u.message);
      if (out) { await tg("sendChatAction", { chat_id: u.message.chat.id, action: "typing" }).catch(() => {}); await tg("sendMessage", { chat_id: u.message.chat.id, text: out.slice(0, 4096) }); state.handled++; }
    }
  }

  async function run() {
    if (!token) { log.log("Set TELEGRAM_BOT_TOKEN (from @BotFather) to start the bot."); return; }
    const me = await tg("getMe", {});
    log.log(`Running as @${me.username}${ai ? ` with ${ai.model}` : " (echo mode: no AI model set)"}`);
    await tg("setMyCommands", { commands: [{ command: "help", description: "What I can do" }, { command: "ping", description: "Check I'm awake" }, { command: "reset", description: "Forget our conversation" }] }).catch(() => {});
    for (;;) {
      try { await pollOnce(); } catch (e) { log.error(String(e)); await new Promise((r) => setTimeout(r, 5000)); }
    }
  }
  return { reply, pollOnce, run, state, hasAi: !!ai };
}

if (process.argv[1] === import.meta.filename) {
  const bot = makeBot(process.env);
  createServer((req, res) => {
    if (new URL(req.url, "http://x").pathname !== "/health") return res.writeHead(404).end();
    // Healthy once it has heard from Telegram in the last two minutes (or while waiting for a token).
    const ok = !process.env.TELEGRAM_BOT_TOKEN || Date.now() - bot.state.lastOkAt < 120_000 || bot.state.lastOkAt === 0;
    res.writeHead(ok ? 200 : 503, { "content-type": "application/json" }).end(JSON.stringify({ ok, handled: bot.state.handled }));
  }).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
  bot.run().catch((e) => { console.error(e); process.exit(1); });
}
