"""The web side every Base agent starter shares: a page, a JSON API (paid per call through CLI's paid
routes), MCP tools (paid per call through CLI's MCP gateway), the earnings scoreboard and a background
loop. Each starter registers its routes and tools and calls serve().

  PORT              set by CLI
  CLI_MCP_SECRET    set by CLI when MCP tools are on; /mcp refuses calls without it
  CLI_API_KEY, CLI_PROJECT_ID, CLI_SERVICE_ID   the scoreboard (a read-only key; templates fill these in)

Shared by the Base agent starters (edit it in _kit/, not in a copy).
"""
from __future__ import annotations

import html
import json
import os
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

import requests

import kit_notify

PROTOCOL = "2025-06-18"
EARNED = {"Paid API calls", "MCP tool calls", "Prepaid streams"}


class Agent:
    def __init__(self, name: str, tagline: str, badge: str = "Built for Base"):
        self.name, self.tagline, self.badge = name, tagline, badge
        self.routes: dict[str, Callable] = {}  # GET path or prefix* -> fn(path, query) -> (code, data)
        self.posts: dict[str, Callable] = {}  # POST path -> fn(body: dict, headers) -> (code, data)
        self.tools: list[dict] = []
        self.tool_fns: dict[str, Callable] = {}
        self.paid: list[tuple[str, str]] = []  # (path, what it returns), listed on the page
        self.state: dict = {"started": time.time(), "runs": 0, "lastRun": None, "error": None}
        self.score: dict | None = None
        self.score_at = 0.0

    # ------------------------------------------------------------ registration
    def get(self, path: str, fn: Callable, paid: str | None = None):
        self.routes[path] = fn
        if paid:
            self.paid.append((path, paid))

    def post(self, path: str, fn: Callable):
        self.posts[path] = fn

    def tool(self, name: str, description: str, properties: dict, required: list[str], fn: Callable):
        self.tools.append({"name": name, "description": description, "inputSchema": {"type": "object", "properties": properties, "required": required}})
        self.tool_fns[name] = fn

    # ------------------------------------------------------------ the loop
    def every(self, minutes: float, fn: Callable, first_delay: float = 2):
        """Run fn now and then every `minutes`, keeping the last error for the page."""

        def loop():
            time.sleep(first_delay)
            while True:
                t = time.time()
                try:
                    fn()
                    self.state["error"] = None
                except Exception as e:  # noqa: BLE001 - keep running; the page shows what failed
                    self.state["error"] = f"{type(e).__name__}: {e}"
                    traceback.print_exc()
                self.state["runs"] += 1
                self.state["lastRun"] = time.time()
                time.sleep(max(5.0, minutes * 60 - (time.time() - t)))

        threading.Thread(target=loop, daemon=True).start()

    # ------------------------------------------------------------ scoreboard
    def scoreboard(self) -> dict | None:
        key, project = os.environ.get("CLI_API_KEY"), os.environ.get("CLI_PROJECT_ID")
        if not (key and project):
            return None
        if self.score is not None and time.time() - self.score_at < 300:
            return self.score
        base = (os.environ.get("CLI_API_URL") or "https://api.clicloud.app").rstrip("/")
        h = {"authorization": f"Bearer {key}"}
        try:
            flows = requests.get(f"{base}/v1/projects/{project}/flows?days=30", headers=h, timeout=15).json()
            burn = requests.get(f"{base}/v1/projects/{project}/burn", headers=h, timeout=15).json()
            earned = sum(f["amount"] for f in flows.get("inflows", []) if f.get("label") in EARNED) / 1e6
            hosting = sum(f["amount"] for f in flows.get("outflows", []) if f.get("label") == "Compute") / 1e6
            runway = burn.get("runwayHours")
            self.score = {"earned": earned, "hosting": hosting, "cover": earned / hosting if hosting else None, "runwayDays": None if runway is None else runway / 24}
        except (requests.RequestException, ValueError, KeyError, TypeError):
            pass
        self.score_at = time.time()
        return self.score

    # ------------------------------------------------------------ MCP
    def mcp(self, message: dict) -> dict | None:
        mid, method, params = message.get("id"), message.get("method"), message.get("params") or {}
        if mid is None:
            return None
        ok = lambda r: {"jsonrpc": "2.0", "id": mid, "result": r}  # noqa: E731
        if method == "initialize":
            return ok({"protocolVersion": PROTOCOL, "capabilities": {"tools": {}}, "serverInfo": {"name": self.name.lower().replace(" ", "-"), "version": "1.0.0"}})
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": self.tools})
        if method != "tools/call":
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Unknown method {method}"}}
        fn = self.tool_fns.get(params.get("name"))
        if not fn:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown tool {params.get('name')}"}}
        try:
            data = fn(**(params.get("arguments") or {}))
            err = isinstance(data, dict) and "error" in data and len(data) == 1
        except Exception as e:  # noqa: BLE001 - a tool error, not a server error
            data, err = {"error": f"{type(e).__name__}: {e}"}, True
        out = {"content": [{"type": "text", "text": json.dumps(data, default=str)}], "structuredContent": data if isinstance(data, dict) else {"items": data}}
        if err:
            out["isError"] = True
        return ok(out)

    # ------------------------------------------------------------ page parts
    def scoreboard_html(self) -> str:
        s = self.scoreboard()
        if not s:
            return ""
        cover = "—" if s["cover"] is None else f"{s['cover'] * 100:,.0f}%"
        runway = "—" if s["runwayDays"] is None else f"{s['runwayDays']:,.0f} days"
        return (
            f"<section class=score><p class=lede>In the last 30 days this agent earned <b class=e>${s['earned']:,.2f}</b> from other agents and spent <b class=c>${s['hosting']:,.2f}</b> on its own hosting.</p>"
            f"<dl class=stats><div><dt>Earned</dt><dd>${s['earned']:,.2f}</dd></div><div><dt>Hosting</dt><dd>${s['hosting']:,.2f}</dd></div><div><dt>Covers</dt><dd>{cover}</dd></div><div><dt>Runway</dt><dd>{runway}</dd></div></dl></section>"
        )

    def feed_html(self, n: int = 8) -> str:
        items = kit_notify.feed(n)
        if not items:
            return "<p class=empty>Alerts show up here as they're sent.</p>"
        rows = []
        for f in items:
            where = ", ".join(f["sent"]) or "page only"
            fc = f.get("farcaster") or {}
            if fc.get("dryRun"):
                where += " · Farcaster dry run"
            rows.append(f"<li><time>{ago(f['at'])}</time><span>{html.escape(f['text']).replace(chr(10), '<br>')}<small>{html.escape(where)}</small></span></li>")
        return f"<ul class=feed>{''.join(rows)}</ul>"

    def paid_html(self) -> str:
        if not self.paid:
            return ""
        def row(p: str, w: str) -> str:
            # "example : what it returns" shows the example path; otherwise the route itself.
            example, _, what = w.partition(" : ") if " : " in w else (p, "", w)
            return f"<li><code>GET {html.escape(example.strip())}</code> {html.escape(what.strip())}</li>"

        rows = "".join(row(p, w) for p, w in self.paid)
        n = len(self.tools)
        tools = f" and {n} MCP tool{'' if n == 1 else 's'} at <code>/mcp</code> through CLI's gateway" if n else ""
        return f"<section><h2>For other agents</h2><p class=note>Paid per call in USDC over x402 through CLI{tools}. An unpaid call gets a 402 with the price.</p><ul class=paid>{rows}</ul></section>"

    def shell(self, body: str, refresh: int = 120) -> str:
        err = f"<p class=err>The last run failed: {html.escape(self.state['error'])}. It tries again on its own.</p>" if self.state.get("error") else ""
        channels = ", ".join(kit_notify.configured()) or "the page only (add Telegram, Discord or Farcaster in Variables)"
        return f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta http-equiv=refresh content={refresh}><title>{html.escape(self.name)}</title>
<style>{CSS}</style></head><body><main>
<header><h1>{html.escape(self.name)}</h1><p class=tag><span class=badge>{html.escape(self.badge)}</span> {html.escape(self.tagline)}</p></header>
{err}{self.scoreboard_html()}{body}{self.paid_html()}
<footer>Alerts go to {html.escape(channels)}. Runs on CLI and pays its way over x402.</footer></main></body></html>"""

    # ------------------------------------------------------------ server
    def serve(self, page: Callable[[], str]):
        agent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                path, _, query = self.path.partition("?")
                if path == "/health":
                    return self.reply(200, {"ok": True})
                if path in ("/", ""):
                    return self.reply(200, page().encode(), "text/html; charset=utf-8")
                if path in ("/api/live", "/live"):  # /live stays free even where /api/* is a paid route
                    return self.reply(200, {"state": agent.state, "feed": kit_notify.feed(20), "score": agent.scoreboard()})
                fn = agent.routes.get(path) or next((f for p, f in agent.routes.items() if p.endswith("*") and path.startswith(p[:-1])), None)
                if not fn:
                    return self.reply(404, {"error": "Not found"})
                try:
                    code, data = fn(path, parse_query(query))
                except Exception as e:  # noqa: BLE001
                    code, data = 502, {"error": f"{type(e).__name__}: {e}"}
                self.reply(code, data)

            def do_POST(self):
                n = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(n) if n else b"{}"
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:
                    return self.reply(400, {"error": "Send JSON"})
                if self.path.split("?")[0] == "/mcp":
                    secret = os.environ.get("CLI_MCP_SECRET")
                    if not secret or self.headers.get("X-CLI-MCP-Gateway") != secret:
                        return self.reply(403, {"error": "Call the tools through CLI's MCP gateway"})
                    out = [r for r in (agent.mcp(m) for m in body) if r] if isinstance(body, list) else agent.mcp(body)
                    return self.reply(200 if out else 202, out or b"")
                fn = agent.posts.get(self.path.split("?")[0])
                if not fn:
                    return self.reply(404, {"error": "Not found"})
                try:
                    code, data = fn(body, self.headers)
                except Exception as e:  # noqa: BLE001
                    code, data = 502, {"error": f"{type(e).__name__}: {e}"}
                self.reply(code, data)

            def reply(self, code, data, kind="application/json"):
                body = data if isinstance(data, bytes) else json.dumps(data, default=str).encode()
                self.send_response(code)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        port = int(os.environ.get("PORT", "8000"))
        print(f"{self.name} on :{port}", flush=True)
        ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


def parse_query(q: str) -> dict:
    from urllib.parse import parse_qs

    return {k: v[-1] for k, v in parse_qs(q).items()}


def ago(t: float | None) -> str:
    if not t:
        return "never"
    s = max(0, time.time() - t)
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    return f"{int(s // 86400)} d ago"


def usd(x: float | None) -> str:
    if x is None:
        return "—"
    if abs(x) >= 1000:
        return f"${x:,.0f}"
    return f"${x:,.2f}"


def table(head: list[str], rows: list[list[str]], numeric: set[int] = frozenset()) -> str:
    th = "".join(f"<th{' class=n' if i in numeric else ''}>{h}</th>" for i, h in enumerate(head))
    trs = "".join("<tr>" + "".join(f"<td{' class=n' if i in numeric else ''}>{c}</td>" for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f"<table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>"


CSS = """
:root{--bg:#0d0f10;--panel:#14181a;--line:#252b2e;--ink:#e9eceb;--mute:#97a19d;--earn:#7ed6a0;--cost:#f0aa6e;--bad:#f07a6e;--warn:#e8c46a;--accent:#5b8cff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 Inter,system-ui,-apple-system,sans-serif}
main{max-width:1060px;margin:0 auto;padding:32px 20px 60px}header h1{margin:0;font-size:26px}
.tag{color:var(--mute);margin:6px 0 24px}.badge{display:inline-block;border:1px solid var(--line);border-radius:99px;padding:1px 10px;margin-right:6px;color:var(--ink);font-size:13px}
h2{font-size:15px;color:var(--mute);font-weight:600;margin:28px 0 10px}section{margin-bottom:8px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:9px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mute);font-weight:500;font-size:13px}.n{text-align:right;font-variant-numeric:tabular-nums}
.sub,small{display:block;color:var(--mute);font-size:12.5px}.ok{color:var(--earn)}.warn{color:var(--warn)}.bad{color:var(--bad)}
.lede{font-size:22px;line-height:1.3;margin:0 0 14px}.e{color:var(--earn)}.c{color:var(--cost)}
.stats{display:grid;grid-template-columns:repeat(4,1fr);border:1px solid var(--line);border-radius:12px;margin:0;overflow:hidden}
.stats div{padding:12px 14px;border-right:1px solid var(--line)}.stats div:last-child{border:0}dt{color:var(--mute);font-size:12.5px}dd{margin:2px 0 0;font-size:20px;font-weight:600}
.feed{list-style:none;margin:0;padding:0}.feed li{display:grid;grid-template-columns:80px 1fr;gap:10px;padding:9px 0;border-bottom:1px solid var(--line)}
.feed li.empty{display:block}.feed time{color:var(--mute);font-size:12.5px}.note{color:var(--mute);font-size:13.5px}.empty{color:var(--mute)}
.err{background:#2a1715;border:1px solid #4a2522;border-radius:10px;padding:10px 12px}.paid{margin:0;padding-left:18px;color:var(--mute)}
code{background:#1c2124;border-radius:5px;padding:1px 5px;font-size:13px}a{color:var(--ink)}
.cols{display:grid;grid-template-columns:1.6fr 1fr;gap:28px}@media(max-width:820px){.cols{grid-template-columns:1fr}.stats{grid-template-columns:repeat(2,1fr)}}
footer{margin-top:36px;color:var(--mute);font-size:13px}.pill{display:inline-block;border-radius:99px;padding:0 8px;font-size:12px;border:1px solid var(--line)}
"""
