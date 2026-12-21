"""Tests on a real Morpho position on Base (cbBTC/USDC market, captured on-chain) and Moonwell maths."""
import os
import unittest
from unittest import mock

from eth_abi import encode

import app

MID = "0x9103c3b4e834476c9a62ea009ba2c884ee42e94e6e314a26f04d312434191836"
WALLET = "0x45d33d728B15555af1327139a601978818Ee72AE"
MARKET = (1098922709285537, 981775699413212084223, 983070065447306, 865910511731762922198, 1797890652, 0)
PARAMS = ("0x833589fcd6edb6e08f4c7c32d4f71b54bda02913", "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf", "0x663becd10dae6c4a3dcd89f1d76c1174199639b9", "0x46415998764c29ab2a25cbea6254146d50d22687", 860000000000000000)
POSITION = (0, 766667355841089, 3117277)
PRICE = 449487381403300000000000000000000000000
RATE = 1560238854  # borrowRateView on the live IRM


def fake_chain():
    i = bytes.fromhex(MID[2:])
    c = app.chain.calldata
    answers = {
        c("market(bytes32)", i): encode(app.MARKET_T, list(MARKET)),
        c("idToMarketParams(bytes32)", i): encode(app.PARAMS_T, list(PARAMS)),
        c("position(bytes32,address)", i, WALLET): encode(["uint256", "uint128", "uint128"], list(POSITION)),
        c("price()"): encode(["uint256"], [PRICE]),
        c("borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))", PARAMS, MARKET): encode(["uint256"], [RATE]),
    }
    return lambda calls, chunk=150: [answers.get(d) for _, d in calls]


class Morpho(unittest.TestCase):
    def test_real_position_health_and_liquidation_price(self):
        with mock.patch.object(app.chain, "multicall", side_effect=fake_chain()), mock.patch.object(app.chain, "prices", return_value={PARAMS[0]: 1.0, PARAMS[1]: 44950.0}):
            [p] = app.read_morpho(WALLET, [MID])
        self.assertEqual(p["market"], "cbBTC/USDC")
        self.assertAlmostEqual(p["collateral"], 0.03117277)
        self.assertAlmostEqual(p["debt"], 870.4, delta=1.0)  # borrow shares at the market's share price
        self.assertAlmostEqual(p["price"], 44948.7, delta=1.0)  # the oracle's USDC per cbBTC
        self.assertAlmostEqual(p["health"], 0.03117277 * 44948.738 * 0.86 / p["debt"], places=3)
        self.assertGreater(p["health"], 1.3)
        self.assertAlmostEqual(p["liquidationPrice"], p["price"] / p["health"])
        self.assertAlmostEqual(p["borrowApy"], 5.04, delta=0.05)
        self.assertEqual(p["url"], f"https://app.morpho.org/base/market/{MID}")

    def test_shares_round_up_like_morpho(self):
        self.assertEqual(app.to_assets_up(1, 0, 0), 1)
        self.assertEqual(app.to_assets_up(10**6, 999_999, 0), 1_000_000)

    def test_finds_markets_through_the_api(self):
        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return {"data": [{"market_id": MID, "borrow_shares": "5", "collateral_assets": "1"}, {"market_id": "0x00", "borrow_shares": "0", "collateral_assets": "0"}]}

        with mock.patch.object(app.requests, "get", return_value=R()) as g:
            self.assertEqual(app.morpho_markets(WALLET), [MID])
        self.assertIn(f"/v0/blue/users/{WALLET}/positions", g.call_args[0][0])


class Moonwell(unittest.TestCase):
    def test_health_is_weighted_collateral_over_debt(self):
        rows = [{"collateralUsd": 1000, "debtUsd": 0, "collateralFactor": 0.8}, {"collateralUsd": 0, "debtUsd": 500, "collateralFactor": 0.88}]
        self.assertAlmostEqual(app.moonwell_health(rows), 1.6)
        self.assertIsNone(app.moonwell_health([{"collateralUsd": 5, "debtUsd": 0, "collateralFactor": 0.8}]))

    def test_reads_an_account_from_the_comptroller(self):
        m_weth, m_usdc = "0x628ff693426583D9a7FB391E54366292F509D457", "0xEdc817A28E8B93B03976FBd4a3dDBc9f7D176c22"
        reads = {"getAssetsIn(address)": ([m_weth, m_usdc],), "oracle()": ("0xEC942bE8A8114bFD0396A5052c36027f2cA6a9d0",)}
        # 1 WETH supplied at $2,000 (price 2000e18 for 18 decimals), 600 USDC borrowed (price 1e30 for 6 decimals).
        snaps = [(0, 50 * 10**8, 0, 2 * 10**26), (0, 0, 600 * 10**6, 10**18)]
        multi = snaps + [(True, 8 * 10**17), (True, 88 * 10**16)] + [(2000 * 10**18,), (10**30,)] + [("mWETH",), ("mUSDC",)] + [(1000,), (1500,)] + [(500,), (700,)]
        with mock.patch.object(app.chain, "read", side_effect=lambda to, sig, ret, *a, **k: reads[sig]), mock.patch.object(app.chain, "multiread", return_value=multi):
            [p] = app.read_moonwell(WALLET)
        self.assertAlmostEqual(p["collateralUsd"], 2000.0)
        self.assertAlmostEqual(p["debtUsd"], 600.0)
        self.assertAlmostEqual(p["health"], 2000 * 0.8 / 600)
        self.assertEqual(p["market"], "WETH + USDC")


class Alerts(unittest.TestCase):
    def setUp(self):
        app.STATE["positions"] = {}
        app.notify.FEED.clear()

    def run_with(self, health, rate=5.0):
        row = {"protocol": "Morpho", "wallet": WALLET, "id": MID, "market": "cbBTC/USDC", "url": "u", "health": health, "dropToLiquidation": (1 - 1 / health) * 100,
               "liquidationPrice": 40000, "debtSymbol": "USDC", "collateralSymbol": "cbBTC", "borrowApy": rate}
        with mock.patch.dict(os.environ, {"WALLETS": WALLET}), mock.patch.object(app, "morpho_markets", return_value=[MID]), mock.patch.object(app, "read_morpho", return_value=[dict(row)]), mock.patch.object(app, "read_moonwell", return_value=[]):
            return app.check()

    def test_warns_once_then_escalates_then_clears(self):
        self.assertEqual(self.run_with(1.4), [])
        sent = self.run_with(1.2)
        self.assertEqual(len(sent), 1)
        self.assertIn("Getting close to liquidation", sent[0])
        self.assertIn("Liquidation at 40,000 USDC per cbBTC", sent[0])
        self.assertEqual(self.run_with(1.19), [])  # same level, barely moved: no repeat
        self.assertIn("Liquidation risk", self.run_with(1.05)[0])
        self.run_with(1.5)
        self.assertIn("Back to safe", app.notify.feed(1)[0]["text"])

    def test_rate_jump(self):
        self.run_with(2.0, rate=5.0)
        sent = self.run_with(2.0, rate=9.0)
        self.assertIn("Borrow rate up", sent[0])
        self.assertIn("from 5.00% to 9.00%", sent[0])


class Surface(unittest.TestCase):
    def test_api_checks_its_input_and_page_renders(self):
        self.assertEqual(app.api_positions("/api/positions/nope", {})[0], 400)
        self.assertEqual(app.api_markets("", {"ids": "x"})[0], 400)
        with mock.patch.dict(os.environ, {"WALLETS": ""}):
            self.assertIn("Add WALLETS", app.page())
        tools = app.agent.mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["lending_positions", "morpho_markets"])


if __name__ == "__main__":
    unittest.main()
