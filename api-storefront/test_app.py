import os
import unittest
from unittest import mock

os.environ.pop("UPSTREAM_URL", None)
import app  # noqa: E402


class Storefront(unittest.TestCase):
    def setUp(self):
        app.served.clear()
        app.recent.clear()

    def test_builtin_gas_uses_the_chain_and_eth_price(self):
        with mock.patch.object(app.chain, "rpc", return_value=hex(10_000_000)), mock.patch.object(app.chain, "eth_usd", return_value=2000.0):
            code, data = app.api("/api/base/gas", {})
        self.assertEqual(code, 200)
        self.assertEqual(data["gasPriceGwei"], 0.01)
        self.assertAlmostEqual(data["swapCostUsd"], 0.01 * 1e-9 * 180_000 * 2000, places=9)
        self.assertEqual(app.served["/api/base/gas"], 1)

    def test_prices_checks_its_input(self):
        self.assertEqual(app.api("/api/base/prices", {"tokens": "nope"})[0], 400)
        with mock.patch.object(app.chain, "prices", return_value={"0x833589fcd6edb6e08f4c7c32d4f71b54bda02913": 1.0}):
            code, data = app.api("/api/base/prices", {"tokens": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"})
        self.assertEqual(code, 200)
        self.assertEqual(data["prices"][0], {"address": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "symbol": "USDC", "usd": 1.0})

    def test_token_counts_under_its_endpoint(self):
        with mock.patch.object(app.chain, "multiread", return_value=[(10**15,)]), mock.patch.object(app.chain, "prices", return_value={"0x833589fcd6edb6e08f4c7c32d4f71b54bda02913": 1.0}):
            code, data = app.api("/api/base/token/0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", {})
        self.assertEqual(code, 200)
        self.assertEqual(data["totalSupply"], 1e9)
        self.assertEqual(app.served["/api/base/token/0x…"], 1)

    def test_forwards_to_your_api_with_its_secret_header(self):
        class R:
            status_code, headers, text = 200, {"content-type": "application/json"}, ""

            def json(self):
                return {"hello": "world"}

        env = {"UPSTREAM_URL": "https://api.example.com/v2/", "UPSTREAM_HEADER": "Authorization: Bearer s3cret", "ENDPOINTS": "/weather|Today's weather"}
        with mock.patch.dict(os.environ, env), mock.patch.object(app.requests, "get", return_value=R()) as g:
            code, data = app.api("/api/weather", {"city": "Toronto"})
            self.assertEqual(app.endpoints(), [("/api/weather", "Today's weather")])
        self.assertEqual((code, data), (200, {"hello": "world"}))
        self.assertEqual(g.call_args[0][0], "https://api.example.com/v2/weather?city=Toronto")
        self.assertEqual(g.call_args[1]["headers"]["Authorization"], "Bearer s3cret")

    def test_mcp_tool_and_page(self):
        with mock.patch.object(app.chain, "rpc", return_value=hex(10_000_000)), mock.patch.object(app.chain, "eth_usd", return_value=2000.0):
            r = app.agent.mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "call_api", "arguments": {"path": "/api/base/gas"}}})
        self.assertNotIn("isError", r["result"])
        page = app.page()
        self.assertIn("402 Payment Required", page)
        self.assertIn("GET /api/base/gas", page)


if __name__ == "__main__":
    unittest.main()
