// A JSON REST API on Postgres: tasks you can list, create, update and delete, guarded by an API key.
// A starting point for any API: copy the tasks routes for your own resources.
//   GET    /tasks            list (?done=true|false, ?limit=, ?offset=)
//   POST   /tasks            create {"title": "...", "done": false}
//   GET    /tasks/:id        one task
//   PATCH  /tasks/:id        change title and/or done
//   DELETE /tasks/:id        delete
// Send the key as "Authorization: Bearer <API_KEY>". GET / describes the API; GET /health for CLI.
// Variables: DATABASE_URL (CLI sets it), API_KEY (CLI makes one), CORS_ORIGIN (optional, for browsers).
import { createServer } from "node:http";
import { timingSafeEqual } from "node:crypto";

export const SCHEMA = "CREATE TABLE IF NOT EXISTS tasks (id BIGSERIAL PRIMARY KEY, title TEXT NOT NULL, done BOOLEAN NOT NULL DEFAULT false, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now())";
const same = (a, b) => !!a && !!b && a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));

export class HttpError extends Error { constructor(status, code, message) { super(message); this.status = status; this.code = code; } }

/** Checks a task body. partial: only the fields present are required to be valid (PATCH). */
export function parseTask(body, partial = false) {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new HttpError(400, "bad_body", "Send a JSON object.");
  const out = {};
  if ("title" in body || !partial) {
    if (typeof body.title !== "string" || !body.title.trim() || body.title.length > 500) throw new HttpError(400, "bad_title", "title must be text, 1–500 characters.");
    out.title = body.title.trim();
  }
  if ("done" in body) {
    if (typeof body.done !== "boolean") throw new HttpError(400, "bad_done", "done must be true or false.");
    out.done = body.done;
  }
  if (partial && !Object.keys(out).length) throw new HttpError(400, "nothing_to_change", "Send title and/or done.");
  return out;
}

const readJson = (req) => new Promise((ok, no) => { let b = ""; req.on("data", (c) => { b += c; if (b.length > 100_000) { no(new HttpError(413, "too_large", "Body too large.")); req.destroy(); } }); req.on("end", () => { try { ok(b ? JSON.parse(b) : {}); } catch { no(new HttpError(400, "bad_json", "That isn't valid JSON.")); } }); });
const row = (r) => r && { id: Number(r.id), title: r.title, done: r.done, createdAt: r.created_at, updatedAt: r.updated_at };

export function makeHandler(db, env) {
  return async (req, res) => {
    const url = new URL(req.url, "http://x");
    const cors = env.CORS_ORIGIN ? { "access-control-allow-origin": env.CORS_ORIGIN, "access-control-allow-headers": "authorization, content-type", "access-control-allow-methods": "GET, POST, PATCH, DELETE" } : {};
    const json = (status, body) => res.writeHead(status, { "content-type": "application/json", ...cors }).end(body === undefined ? "" : JSON.stringify(body));
    try {
      if (req.method === "OPTIONS") return json(204);
      if (url.pathname === "/health") return json(200, { ok: true });
      if (url.pathname === "/") return json(200, { name: "Tasks API", auth: "Authorization: Bearer <API_KEY>", routes: ["GET /tasks", "POST /tasks", "GET /tasks/:id", "PATCH /tasks/:id", "DELETE /tasks/:id"] });
      if (!env.API_KEY) throw new HttpError(503, "no_api_key", "Set the API_KEY variable first.");
      if (!same((req.headers.authorization || "").replace(/^Bearer\s+/i, ""), env.API_KEY)) throw new HttpError(401, "unauthorized", "Send Authorization: Bearer <API_KEY>.");
      const m = url.pathname.match(/^\/tasks(?:\/(\d{1,15}))?\/?$/);
      if (!m) throw new HttpError(404, "not_found", "No such route.");
      const id = m[1];
      if (!id && req.method === "GET") {
        const limit = Math.min(Math.max(Number(url.searchParams.get("limit")) || 50, 1), 200);
        const offset = Math.max(Number(url.searchParams.get("offset")) || 0, 0);
        const done = url.searchParams.get("done");
        const filter = done === "true" || done === "false" ? "WHERE done = $3" : "";
        const { rows } = await db.query(`SELECT * FROM tasks ${filter} ORDER BY id DESC LIMIT $1 OFFSET $2`, filter ? [limit, offset, done === "true"] : [limit, offset]);
        return json(200, { tasks: rows.map(row), limit, offset });
      }
      if (!id && req.method === "POST") {
        const t = parseTask(await readJson(req));
        const { rows } = await db.query("INSERT INTO tasks (title, done) VALUES ($1, $2) RETURNING *", [t.title, t.done ?? false]);
        return json(201, { task: row(rows[0]) });
      }
      if (id && req.method === "GET") {
        const { rows } = await db.query("SELECT * FROM tasks WHERE id = $1", [id]);
        if (!rows.length) throw new HttpError(404, "not_found", "No task with that id.");
        return json(200, { task: row(rows[0]) });
      }
      if (id && req.method === "PATCH") {
        const t = parseTask(await readJson(req), true);
        const { rows } = await db.query("UPDATE tasks SET title = COALESCE($2, title), done = COALESCE($3, done), updated_at = now() WHERE id = $1 RETURNING *", [id, t.title ?? null, t.done ?? null]);
        if (!rows.length) throw new HttpError(404, "not_found", "No task with that id.");
        return json(200, { task: row(rows[0]) });
      }
      if (id && req.method === "DELETE") {
        const { rowCount } = await db.query("DELETE FROM tasks WHERE id = $1", [id]);
        if (!rowCount) throw new HttpError(404, "not_found", "No task with that id.");
        return json(204);
      }
      throw new HttpError(405, "method_not_allowed", "That method isn't supported here.");
    } catch (e) {
      if (e instanceof HttpError) return json(e.status, { error: { code: e.code, message: e.message } });
      console.error(e);
      return json(500, { error: { code: "internal", message: "Something went wrong." } });
    }
  };
}

if (process.argv[1] === import.meta.filename) {
  const { default: pg } = await import("pg");
  const db = new pg.Pool({ connectionString: process.env.DATABASE_URL });
  await db.query(SCHEMA);
  createServer(makeHandler(db, process.env)).listen(Number(process.env.PORT) || 3000, "0.0.0.0");
}
