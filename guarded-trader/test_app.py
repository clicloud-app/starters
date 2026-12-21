import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.pop("LIVE", None)
import app  # noqa: E402

PRICE = 2000.0


def fresh(**kw):
    s = {"paused": False, "day": app.today(), "spentUsd": 0.0, "trades": 0, "log": [], "paper": None, "lastDca": 0}
    s.update(kw)
    return s


class Guard(unittest.TestCase):
    def test_each_limit(self):
        t = {"from": app.USDC, "to": app.WETH, "usd": 40}
        self.assertIsNone(app.guard(t, fresh()))
        self.assertIn("per-trade cap", app.guard({**t, "usd": 60}, fresh()))
        self.assertIn("daily cap", app.guard(t, fresh(spentUsd=180)))
        self.assertIn("6 trades today", app.guard(t, fresh(trades=6)))
        self.assertIn("kill switch", app.guard(t, fresh(paused=True)))
        self.assertIn("allowed list", app.guard({**t, "to": "0x940181a94A35A4569E4529A3CDfB74e38FD98631"}, fresh()))
        self.assertIn("bps", app.guard(t, fresh(), quote_usd_out=39.0))  # 250 bps worse than the independent price
        self.assertIsNone(app.guard(t, fresh(), quote_usd_out=39.8))

    def test_daily_usage_resets_on_a_new_day(self):
        s = fresh(day="2000-01-01", spentUsd=199, trades=6)
        self.assertIsNone(app.guard({"from": app.USDC, "to": app.WETH, "usd": 10}, s))
        self.assertEqual(s["spentUsd"], 0.0)


class Strategy(unittest.TestCase):
    def test_rebalance_both_ways_and_inside_the_band(self):
        self.assertEqual(app.plan({"USDC": 1000, "WETH": 0}, PRICE, fresh())["from"], app.USDC)
        sell = app.plan({"USDC": 0, "WETH": 1}, PRICE, fresh())
        self.assertEqual((sell["from"], sell["usd"]), (app.WETH, 1000.0))
        self.assertIsNone(app.plan({"USDC": 1000, "WETH": 0.49}, PRICE, fresh()))  # 49.5% WETH: inside the 5-point band

    def test_dca_waits_for_its_schedule(self):
        with mock.patch.dict(os.environ, {"STRATEGY": "dca", "DCA_USD": "25", "DCA_EVERY_HOURS": "24"}):
            self.assertEqual(app.plan({"USDC": 100, "WETH": 0}, PRICE, fresh())["usd"], 25)
            import time

            self.assertIsNone(app.plan({"USDC": 100, "WETH": 0}, PRICE, fresh(lastDca=time.time())))

    def test_big_wants_are_capped_to_the_per_trade_limit(self):
        self.assertEqual(app.clamp({"from": app.USDC, "to": app.WETH, "usd": 500, "why": "x"})["usd"], 50)


class Steps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DATA = Path(self.tmp.name)
        app.S.clear()
        app.S.update(fresh())
        app.notify.FEED.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def test_dry_run_trades_on_paper_within_the_caps(self):
        with mock.patch.object(app, "eth_price", return_value=PRICE):
            for _ in range(5):
                app.step()
        log = app.S["log"]
        self.assertEqual(len([e for e in log if e.get("simulated")]), 4)  # $50 × 4 = the $200 daily cap
        self.assertIn("daily cap", log[0]["blocked"])
        self.assertAlmostEqual(app.S["paper"]["USDC"], 800)
        self.assertAlmostEqual(app.S["paper"]["WETH"], 200 * 0.997 / PRICE)
        self.assertIn("Dry run: would trade USDC → WETH $50.00", app.notify.feed(5)[-1]["text"])
        self.assertTrue((app.DATA / "trader.json").exists())

    def test_kill_switch_blocks_and_needs_the_admin_key(self):
        with mock.patch.dict(os.environ, {"ADMIN_KEY": "k"}):
            self.assertEqual(app.set_paused(True, {}, {"authorization": "Bearer nope"})[0], 401)
            self.assertEqual(app.set_paused(True, {}, {"authorization": "Bearer k"}), (200, {"paused": True}))
        with mock.patch.object(app, "eth_price", return_value=PRICE):
            e = app.step()
        self.assertIn("kill switch", e["blocked"])

    def test_live_swaps_through_cdp_after_rechecking_the_quote(self):
        class Quote:
            liquidity_available = True
            min_to_amount = str(int(0.0249 * 10**18))  # 0.0249 WETH for $50: 40 bps under the $2,000 price

            async def execute(self):
                return type("R", (), {"transaction_hash": "0xabc"})()

        class Acct:
            address = "0x1111111111111111111111111111111111111111"

            async def quote_swap(self, **kw):
                Acct.kw = kw
                return Quote()

        class Cdp:
            async def close(self):
                pass

        env = {"LIVE": "1", "CDP_API_KEY_ID": "a", "CDP_API_KEY_SECRET": "b", "CDP_WALLET_SECRET": "c"}
        async def acct():
            return Cdp(), Acct()

        async def no_permit(*a):
            return None

        with mock.patch.dict(os.environ, env), mock.patch.object(app, "cdp_account", side_effect=acct), mock.patch.object(app, "ensure_permit2", side_effect=no_permit), \
                mock.patch.object(app, "eth_price", return_value=PRICE), mock.patch.object(app.chain, "multiread", return_value=[(1000 * 10**6,), (0,)]):
            e = app.step()
        self.assertEqual(e["tx"], "0xabc")
        self.assertEqual(Acct.kw["from_amount"], str(50 * 10**6))
        self.assertEqual(Acct.kw["network"], "base")
        self.assertIn("basescan.org/tx/0xabc", app.notify.feed(1)[0]["text"])

    def test_page_and_tools(self):
        with mock.patch.object(app, "eth_price", return_value=PRICE):
            page = app.page()
        self.assertIn("DRY RUN", page)
        r = app.agent.mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "check_trade", "arguments": {"from_token": "USDC", "to_token": "WETH", "usd": 75}}})
        self.assertIn("per-trade cap", r["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
