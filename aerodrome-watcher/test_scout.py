"""Scout mode, the paid API, the MCP tools and the scoreboard. Run: python -m unittest test_scout.py"""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request
from types import SimpleNamespace as NS
from unittest import mock

import cli_api
import mcp
from scout import pool_news, pool_row, rank

A = "0x" + "a" * 40
B = "0x" + "b" * 40


def row(addr, symbol, apr, tvl, em=0.0):
    return {"address": addr, "symbol": symbol, "cl": True, "fee": 0.05, "tvl": tvl, "apr": apr, "volume": 1000.0, "emissionsPerDay": em, "emissionsToken": "AERO"}


POOLS = {A: row(A, "CL100-WETH/USDC", 40.0, 2_000_000, 500.0), B: row(B, "vAMM-TINY/WETH", 900.0, 800.0, 50.0)}


class Scout(unittest.TestCase):
    def test_pool_row_from_sugar(self):
        p = NS(lp=A, symbol="CL100-WETH/USDC", is_cl=True, pool_fee_percentage=0.05, tvl=1_500_000.0, apr=33.3, volume=250_000.0,
               emissions=NS(amount_in_stable=0.01), emissions_token=NS(symbol="AERO"))
        r = pool_row(p)
        self.assertEqual(r["tvl"], 1_500_000.0)
        self.assertAlmostEqual(r["emissionsPerDay"], 864.0)

    def test_rank_skips_tiny_pools(self):
        self.assertEqual([p["symbol"] for p in rank(POOLS)], ["CL100-WETH/USDC"])
        self.assertEqual(len(rank(POOLS, min_tvl=0)), 2)
        self.assertEqual(rank(POOLS, min_tvl=0)[0]["symbol"], "vAMM-TINY/WETH")

    def test_news(self):
        self.assertEqual(pool_news({}, POOLS), [])
        new = {**POOLS, "0x" + "c" * 40: row("0x" + "c" * 40, "CL1-USDC/USDT", 12.0, 90_000)}
        self.assertIn("New pool: CL1-USDC/USDT", pool_news(POOLS, new)[0])
        off = {A: {**POOLS[A], "emissionsPerDay": 0.0}, B: POOLS[B]}
        self.assertIn("Emissions off", pool_news(POOLS, off)[0])
        up = {A: {**POOLS[A], "apr": 85.0}, B: POOLS[B]}
        self.assertIn("APR up", pool_news(POOLS, up)[0])

    def test_scoreboard_numbers(self):
        flows = {"days": 30, "inflows": [{"label": "Paid API calls", "amount": 3_000_000}, {"label": "MCP tool calls", "amount": 1_500_000}, {"label": "Deposits", "amount": 5_000_000}],
                 "outflows": [{"label": "Compute", "amount": 3_000_000}], "balance": 6_500_000}
        s = cli_api.summarize(flows, {"runwayHours": 480, "perHour": 4000}, [{"payer": B, "amount": 10_000, "path": "/api/opportunities", "at": 1}])
        self.assertEqual(s["earned"], 4.5)
        self.assertEqual(s["hosting"], 3.0)
        self.assertEqual(s["cover"], 1.5)
        self.assertEqual(s["runwayDays"], 20)
        self.assertEqual(s["recent"][0]["amount"], 0.01)


class Tools:
    def top_pools(self, sort, limit, min_tvl):
        return {"pools": rank(POOLS, limit, min_tvl, sort)}

    def pool(self, address):
        return POOLS.get(address.lower())

    def wallet(self, address):
        return {"wallet": address, "positions": []}


class Mcp(unittest.TestCase):
    def test_only_the_gateway_may_call(self):
        with mock.patch.dict(os.environ, {"CLI_MCP_SECRET": "s3cret"}):
            self.assertTrue(mcp.authorized({"X-CLI-MCP-Gateway": "s3cret"}))
            self.assertFalse(mcp.authorized({"X-CLI-MCP-Gateway": "nope"}))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(mcp.authorized({"X-CLI-MCP-Gateway": ""}))

    def test_protocol(self):
        t = Tools()
        self.assertEqual(mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, t)["result"]["serverInfo"]["name"], "aerodrome-scout")
        self.assertIsNone(mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, t))
        names = [x["name"] for x in mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, t)["result"]["tools"]]
        self.assertEqual(names, ["aerodrome_top_pools", "aero_allocation", "aerodrome_pool", "aerodrome_wallet_positions"])
        r = mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "aerodrome_top_pools", "arguments": {"limit": 5}}}, t)["result"]
        self.assertEqual(json.loads(r["content"][0]["text"])["pools"][0]["symbol"], "CL100-WETH/USDC")
        bad = mcp.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "aerodrome_pool", "arguments": {"address": "nope"}}}, t)["result"]
        self.assertTrue(bad["isError"])
        self.assertEqual(mcp.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "x"}}, t)["error"]["code"], -32602)


class Server(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"WALLETS": "", "STATE_PATH": os.path.join(self.dir.name, "s.json"), "CLI_MCP_SECRET": "s3cret", "PORT": "18765", "SUMMARY_HOUR_UTC": "off"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.dir.cleanup()

    def test_scan_api_mcp_and_page(self):
        import app

        w = app.Watch()
        self.assertTrue(w.scout)
        sent = []

        async def first():
            return dict(POOLS)

        async def second():
            return {**POOLS, "0x" + "c" * 40: row("0x" + "c" * 40, "CL1-USDC/USDT", 12.0, 90_000)}

        with mock.patch("notify.send", lambda m, *_b: sent.append(m)):
            w.scan(first)
            w.scan(second)
        self.assertEqual(len(sent), 1)
        self.assertEqual(app.api(w, "/api/opportunities", "limit=1")[1]["pools"][0]["symbol"], "CL100-WETH/USDC")
        self.assertEqual(app.api(w, f"/api/pools/{A}", "")[0], 200)
        self.assertEqual(app.api(w, "/api/pools/nope", "")[0], 400)

        threading.Thread(target=app.serve, args=(w,), daemon=True).start()
        time.sleep(0.3)
        base = "http://127.0.0.1:18765"

        def post(body, secret="s3cret"):
            req = urllib.request.Request(base + "/mcp", data=json.dumps(body).encode(), headers={"content-type": "application/json", "X-CLI-MCP-Gateway": secret})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()

        self.assertEqual(post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, secret="wrong")[0], 403)
        code, body = post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(code, 200)
        self.assertEqual(len(json.loads(body)["result"]["tools"]), 4)
        with urllib.request.urlopen(base + "/api/opportunities?sort=tvl") as r:
            self.assertEqual(json.loads(r.read())["sort"], "tvl")

        score = cli_api.summarize({"days": 30, "inflows": [{"label": "MCP tool calls", "amount": 4_000_000}], "outflows": [{"label": "Compute", "amount": 2_000_000}], "balance": 1}, {"runwayHours": 240})
        html = app.page(w, score)
        self.assertIn("earned <b class=e>$4.00</b>", html)
        self.assertIn("200%", html)
        self.assertIn("CL100-WETH/USDC", html)
        self.assertIn("New pool: CL1-USDC/USDT", html)


if __name__ == "__main__":
    unittest.main()


class PoolNewsCap(unittest.TestCase):
    def test_many_changes_become_one_message(self):
        import scout
        prev = {f"p{i}": {"tvl": 1e6, "apr": 10, "emissionsPerDay": 1, "emissionsToken": "AERO", "symbol": f"P{i}"} for i in range(8)}
        now = {k: dict(v, emissionsPerDay=0) for k, v in prev.items()}
        msgs = scout.pool_news(prev, now)
        self.assertEqual(len(msgs), 1)
        self.assertTrue(msgs[0].startswith("8 pool changes this scan"))
