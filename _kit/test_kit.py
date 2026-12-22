import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import kit_chain  # noqa: E402
import kit_notify  # noqa: E402
import kit_web  # noqa: E402
from eth_abi import encode  # noqa: E402

import sync  # noqa: E402


class Chain(unittest.TestCase):
    def test_calldata_matches_known_selectors(self):
        self.assertEqual(kit_chain.calldata("decimals()")[:10], "0x313ce567")
        d = kit_chain.calldata("position(bytes32,address)", bytes.fromhex("9103c3b4e834476c9a62ea009ba2c884ee42e94e6e314a26f04d312434191836"), "0x45d33d728b15555af1327139a601978818ee72ae")
        self.assertTrue(d.startswith("0x93c52062"))
        self.assertEqual(len(d), 2 + 8 + 128)

    def test_multicall_decodes_and_marks_failures(self):
        inner = [(True, encode(["uint8"], [6])), (False, b"")]
        raw = encode(["(bool,bytes)[]"], [inner])
        with mock.patch.object(kit_chain, "call", return_value=raw) as c:
            got = kit_chain.multiread([("0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "decimals()", ["uint8"], ()), ("0x0000000000000000000000000000000000000001", "decimals()", ["uint8"], ())])
        self.assertEqual(got[0], (6,))
        self.assertIsNone(got[1])
        self.assertEqual(c.call_args[0][0], kit_chain.MULTICALL3)

    def test_rpc_falls_back_and_stops_on_revert(self):
        calls = []

        class R:
            def __init__(self, j):
                self.j = j

            def json(self):
                return self.j

        def post(url, json, timeout):
            calls.append(url)
            return R({"error": {"message": "rate limited"}}) if url == "https://base-rpc.publicnode.com" else R({"result": "0x10"})

        with mock.patch.dict(os.environ, {"RPC_URL": ""}), mock.patch.object(kit_chain.requests, "post", side_effect=post):
            self.assertEqual(kit_chain.block_number(), 16)
        self.assertEqual(calls, ["https://base-rpc.publicnode.com", "https://mainnet.base.org"])
        with mock.patch.object(kit_chain.requests, "post", return_value=R({"error": {"code": 3, "message": "execution reverted"}})):
            with self.assertRaises(kit_chain.RpcError):
                kit_chain.call("0x0000000000000000000000000000000000000001", "0x")

    def test_sepolia_never_falls_back_to_mainnet(self):
        with mock.patch.dict(os.environ, {"NETWORK": "base-sepolia", "RPC_URL": ""}):
            self.assertEqual(kit_chain.rpcs(), ["https://base-sepolia-rpc.publicnode.com", "https://sepolia.base.org"])
            self.assertEqual(kit_chain.chain_id(), 84532)
        with mock.patch.dict(os.environ, {"NETWORK": "", "RPC_URL": "https://my.rpc"}):
            self.assertEqual(kit_chain.rpcs()[0], "https://my.rpc")
            self.assertEqual(kit_chain.chain_id(), 8453)

    def test_logs_halves_a_refused_range(self):
        seen = []

        def rpc(method, params):
            f = params[0]
            span = int(f["toBlock"], 16) - int(f["fromBlock"], 16) + 1
            seen.append(span)
            if span > 1000:
                raise kit_chain.RpcError("range too large")
            return [{"blockNumber": f["fromBlock"]}]

        with mock.patch.object(kit_chain, "rpc", side_effect=rpc):
            out = kit_chain.logs(None, [], 0, 2999)
        self.assertEqual(seen[0], 2000)
        self.assertEqual(len(out), 3)

    def test_prices_from_defillama(self):
        class R:
            def json(self):
                return {"coins": {"base:0x940181a94a35a4569e4529a3cdfb74e38fd98631": {"price": 0.385}}}

        kit_chain._prices.clear()
        with mock.patch.object(kit_chain.requests, "get", return_value=R()) as g:
            p = kit_chain.prices(["0x940181a94A35A4569E4529A3CDfB74e38FD98631"])
        self.assertAlmostEqual(p["0x940181a94a35a4569e4529a3cdfb74e38fd98631"], 0.385)
        self.assertIn("coins.llama.fi", g.call_args[0][0])


class Notify(unittest.TestCase):
    def test_farcaster_dry_run_without_neynar(self):
        with mock.patch.dict(os.environ, {"NEYNAR_API_KEY": "", "NEYNAR_SIGNER_UUID": "", "FARCASTER_CHANNEL": "base"}):
            item = kit_notify.send("Hello Base")
        self.assertTrue(item["farcaster"]["dryRun"])
        self.assertEqual(item["farcaster"]["would"], {"text": "Hello Base", "channel_id": "base"})
        self.assertEqual(kit_notify.feed(1)[0]["text"], "Hello Base")

    def test_casts_through_neynar_when_set(self):
        class R:
            status_code, content = 200, b"x"

            def json(self):
                return {"cast": {"hash": "0xabc"}}

        with mock.patch.dict(os.environ, {"NEYNAR_API_KEY": "k", "NEYNAR_SIGNER_UUID": "s"}), mock.patch.object(kit_notify.requests, "post", return_value=R()) as p:
            out = kit_notify.cast_text("gm")
        self.assertEqual(out["hash"], "0xabc")
        self.assertEqual(p.call_args[0][0], "https://api.neynar.com/v2/farcaster/cast")
        self.assertEqual(p.call_args[1]["json"]["signer_uuid"], "s")
        self.assertEqual(p.call_args[1]["headers"]["x-api-key"], "k")

    def test_fit_trims_to_the_cast_limit(self):
        t = kit_notify.fit("word " * 200)
        self.assertLessEqual(len(t.encode()), 320)
        self.assertTrue(t.endswith("…"))


class Web(unittest.TestCase):
    def test_mcp_lists_and_calls_tools(self):
        a = kit_web.Agent("Test Agent", "x")
        a.tool("echo", "Echo it", {"x": {"type": "string"}}, ["x"], lambda x: {"x": x})
        self.assertEqual(a.mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"][0]["name"], "echo")
        r = a.mcp({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "echo", "arguments": {"x": "hi"}}})
        self.assertEqual(json.loads(r["result"]["content"][0]["text"]), {"x": "hi"})
        bad = a.mcp({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "echo", "arguments": {}}})
        self.assertTrue(bad["result"]["isError"])
        self.assertIsNone(a.mcp({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_page_shell_lists_paid_routes(self):
        a = kit_web.Agent("Test Agent", "Watches things")
        a.get("/api/x", lambda p, q: (200, {}), paid="Things")
        a.get("/api/y/*", lambda p, q: (200, {}), paid="/api/y/0x… : One thing")
        page = a.shell("<p>body</p>")
        self.assertIn("GET /api/x", page)
        self.assertIn("<code>GET /api/y/0x…</code> One thing", page)
        self.assertIn("Built for Base", page)


class Copies(unittest.TestCase):
    def test_every_starter_has_the_current_kit(self):
        for s in sync.STARTERS:
            for f in sync.KIT:
                copy = sync.ROOT / s / f.name
                self.assertTrue(copy.exists(), f"{s} is missing {f.name}: run python _kit/sync.py")
                self.assertEqual(copy.read_text(), f.read_text(), f"{s}/{f.name} is out of date: run python _kit/sync.py")


if __name__ == "__main__":
    unittest.main()
