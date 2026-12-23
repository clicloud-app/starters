import { test } from "node:test";
import assert from "node:assert/strict";
import { Readable } from "node:stream";
import { makeHandler, parseTask } from "./server.js";

function fakeDb() {
  const tasks = new Map();
  let next = 1;
  return {
    async query(sql, p = []) {
      const now = new Date();
      if (sql.startsWith("INSERT")) { const t = { id: next++, title: p[0], done: p[1], created_at: now, updated_at: now }; tasks.set(String(t.id), t); return { rows: [t] }; }
      if (sql.startsWith("SELECT * FROM tasks WHERE id")) return { rows: tasks.has(p[0]) ? [tasks.get(p[0])] : [] };
      if (sql.startsWith("SELECT")) return { rows: [...tasks.values()].filter((t) => p.length < 3 || t.done === p[2]).reverse() };
      if (sql.startsWith("UPDATE")) { const t = tasks.get(p[0]); if (!t) return { rows: [] }; if (p[1] !== null) t.title = p[1]; if (p[2] !== null) t.done = p[2]; return { rows: [t] }; }
      if (sql.startsWith("DELETE")) return { rowCount: tasks.delete(p[0]) ? 1 : 0 };
    },
  };
}
const call = (h, method, path, body, key = "k3y") => new Promise((ok) => {
  const req = Object.assign(Readable.from(body ? [JSON.stringify(body)] : []), { method, url: path, headers: key ? { authorization: `Bearer ${key}` } : {} });
  const res = { status: 0, body: "", writeHead(s) { this.status = s; return this; }, end(b = "") { this.body = b; this.json = b ? JSON.parse(b) : null; ok(this); } };
  h(req, res);
});

test("parseTask", () => {
  assert.deepEqual(parseTask({ title: " A ", done: true }), { title: "A", done: true });
  assert.throws(() => parseTask({ title: "" }), /title/);
  assert.throws(() => parseTask({}, true), /Send title/);
  assert.deepEqual(parseTask({ done: false }, true), { done: false });
});

test("CRUD with an API key", async () => {
  const h = makeHandler(fakeDb(), { API_KEY: "k3y" });
  assert.equal((await call(h, "GET", "/tasks", null, "wrong")).status, 401);
  const made = await call(h, "POST", "/tasks", { title: "Ship it" });
  assert.equal(made.status, 201);
  const id = made.json.task.id;
  assert.equal((await call(h, "PATCH", `/tasks/${id}`, { done: true })).json.task.done, true);
  assert.equal((await call(h, "GET", "/tasks?done=true")).json.tasks.length, 1);
  assert.equal((await call(h, "GET", "/tasks?done=false")).json.tasks.length, 0);
  assert.equal((await call(h, "DELETE", `/tasks/${id}`)).status, 204);
  assert.equal((await call(h, "GET", `/tasks/${id}`)).status, 404);
  assert.equal((await call(h, "POST", "/tasks", { title: 5 })).json.error.code, "bad_title");
  assert.equal((await call(h, "GET", "/", null, null)).status, 200);
});
