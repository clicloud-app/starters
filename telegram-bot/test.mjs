import { test } from "node:test";
import assert from "node:assert/strict";
import { makeBot } from "./server.js";

const quiet = { log() {}, error() {} };
const msg = (text, extra = {}) => ({ text, chat: { id: 7 }, from: { id: 42, first_name: "Ada" }, ...extra });

test("echo mode without an AI model", async () => {
  const bot = makeBot({ TELEGRAM_BOT_TOKEN: "t" }, { log: quiet });
  assert.equal(bot.hasAi, false);
  assert.equal(await bot.reply(msg("/ping")), "pong");
  assert.match(await bot.reply(msg("/start")), /Hi Ada/);
  assert.equal(await bot.reply(msg("hello")), "hello");
  assert.equal(await bot.reply(msg("")), null);
});

test("AI mode keeps a short history and honours ALLOWED_USERS", async () => {
  const sent = [];
  const fetchFn = async (_url, init) => { sent.push(JSON.parse(init.body)); return { ok: true, json: async () => ({ choices: [{ message: { content: "hi there" } }] }) }; };
  const bot = makeBot({ TELEGRAM_BOT_TOKEN: "t", OPENAI_API_KEY: "k", ALLOWED_USERS: "42" }, { fetchFn, log: quiet });
  assert.equal(await bot.reply(msg("hello")), "hi there");
  await bot.reply(msg("again"));
  assert.equal(sent[1].messages.filter((m) => m.role !== "system").length, 3);
  assert.match(await bot.reply(msg("x", { from: { id: 1 } })), /only answer/);
  await bot.reply(msg("/reset"));
  await bot.reply(msg("fresh"));
  assert.equal(sent.at(-1).messages.length, 2);
});

test("polls Telegram and answers each message once", async () => {
  const calls = [];
  const fetchFn = async (url, init) => {
    const method = url.split("/").pop();
    calls.push(method);
    const result = method === "getUpdates" ? [{ update_id: 5, message: msg("/ping") }] : true;
    return { ok: true, json: async () => ({ ok: true, result }) };
  };
  const bot = makeBot({ TELEGRAM_BOT_TOKEN: "t" }, { fetchFn, log: quiet });
  await bot.pollOnce();
  assert.equal(bot.state.offset, 6);
  assert.ok(calls.includes("sendMessage"));
  assert.equal(bot.state.handled, 1);
});
