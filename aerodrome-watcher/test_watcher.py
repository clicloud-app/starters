"""Run with: python -m unittest test_watcher.py  (no network, no Sugar install needed)."""
import json
import os
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from watcher import changes, snapshot, summary

W = "0x1111111111111111111111111111111111111111"


def token(sym, dec=18):
    return NS(symbol=sym, decimals=dec)


def pool(tick=100, cl=True, lp="0xPOOL"):
    return NS(
        lp=lp, symbol="CL100-WETH/USDC" if cl else "vAMM-WETH/USDC", is_cl=cl, tick=tick,
        token0=token("WETH"), token1=token("USDC", 6),
        reserve0=NS(price=NS(price=3000.0)), reserve1=NS(price=NS(price=1.0)),
        emissions_token=token("AERO"), emissions=NS(price=NS(price=0.8)), apr=42.0,
    )


def position(tick=100, lower=0, upper=200, cl=True, pid=7, emissions=0):
    p = pool(tick, cl)
    return NS(
        id=pid, pool=p, liquidity=1, staked=1, amount_token0=10**18, amount_token1=1000 * 10**6,
        staked_token0=0, staked_token1=0, unstaked_earned0=10**16, unstaked_earned1=5 * 10**6,
        emissions_earned=emissions, tick_lower=lower, tick_upper=upper,
        is_in_range=cl and lower <= tick < upper,
    )


class Watcher(unittest.TestCase):
    def test_snapshot_values(self):
        s = snapshot(W, [position(emissions=50 * 10**18)])
        (p,) = s.values()
        self.assertTrue(p["in_range"])
        self.assertAlmostEqual(p["value_usd"], 4000.0)
        self.assertAlmostEqual(p["fees_usd"], 35.0)
        self.assertAlmostEqual(p["emissions_usd"], 40.0)

    def test_first_look_is_quiet(self):
        self.assertEqual(changes({}, snapshot(W, [position()])), [])

    def test_out_of_range_then_back(self):
        a = snapshot(W, [position(tick=100)])
        b = snapshot(W, [position(tick=250)])
        (msg,) = changes(a, b)
        self.assertIn("Out of range: CL100-WETH/USDC #7", msg)
        self.assertIn("above your range", msg)
        (back,) = changes(b, a)
        self.assertIn("Back in range", back)

    def test_basic_pools_have_no_range(self):
        a = snapshot(W, [position(cl=False, pid=0)])
        self.assertIsNone(next(iter(a.values()))["in_range"])
        self.assertEqual(changes(a, a), [])

    def test_opened_and_closed(self):
        a = snapshot(W, [position(pid=1)])
        b = snapshot(W, [position(pid=1), position(pid=2)])
        self.assertIn("New position", changes(a, b)[0])
        self.assertIn("closed or moved", changes(b, a)[0])

    def test_emissions_alert_fires_once(self):
        a = snapshot(W, [position(emissions=10 * 10**18)])  # $8
        b = snapshot(W, [position(emissions=30 * 10**18)])  # $24
        c = snapshot(W, [position(emissions=40 * 10**18)])  # $32
        self.assertEqual(len(changes(a, b, 20)), 1)
        self.assertEqual(changes(b, c, 20), [])

    def test_summary(self):
        text = summary(snapshot(W, [position(tick=250)]))
        self.assertIn("OUT OF RANGE", text)
        self.assertIn("Total $4,000.00", text)


class App(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"WALLETS": W, "STATE_PATH": os.path.join(self.dir.name, "s.json"), "SUMMARY_HOUR_UTC": "off"}, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.dir.cleanup()

    def test_rejects_bad_wallets(self):
        import app

        with mock.patch.dict(os.environ, {"WALLETS": "vitalik.eth"}):
            with self.assertRaises(SystemExit):
                app.wallets()

    def test_look_alerts_and_keeps_state(self):
        import app

        sent = []
        snaps = iter([snapshot(W, [position(tick=100)]), snapshot(W, [position(tick=250)])])

        async def read(_wallets):
            return next(snaps)

        with mock.patch("notify.send", lambda m, *_b: sent.append(m)):
            w = app.Watch()
            w.look(read)
            w.look(read)
        self.assertIn("Watching 1 Aerodrome position", sent[0])
        self.assertTrue(any("Out of range" in m for m in sent))
        saved = json.loads(open(os.environ["STATE_PATH"]).read())
        self.assertFalse(next(iter(saved["now"].values()))["in_range"])
        self.assertIn("Out of range", app.page(w))

    def test_a_failed_read_keeps_the_last_good_look(self):
        import app

        async def ok(_w):
            return snapshot(W, [position()])

        async def boom(_w):
            raise ConnectionError("rpc down")

        with mock.patch("notify.send", lambda _m, *_b: None):
            w = app.Watch()
            w.look(ok)
            w.look(boom)
        self.assertEqual(len(w.now), 1)
        self.assertIn("rpc down", w.error)
        self.assertIn("checking positions (just now) failed: ConnectionError: rpc down", app.page(w))


if __name__ == "__main__":
    unittest.main()
